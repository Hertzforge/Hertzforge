"""Where the sensors are and how they are turned, from the motion they
measured and nothing else.

Below its first elastic mode a structure moves as a rigid body, and a
channel at position r measuring along the unit vector d reads

    a(t) = d . a0(t) + (r x d) . alpha(t)

where a0 is the body's translation and alpha its rotation. So the
low-frequency part of n channels is L q(t): q the six rigid motions and
L (n, 6) one row per channel, [d, r x d], the line the channel measures
along. The data gives L's column space, as the six dominant directions
of the channels' co-spectrum in a low band (`rigid_motion`). It does not
give L, since L M spans the same space for any 6 x 6 M. What picks M is
what every row of a true L satisfies: d is a unit vector, d and r x d are
at right angles, the axes of one sensor are at right angles to each
other, and the lines of one sensor meet at a point. The position and the
turn of every sensor are fitted to that together, from random starts, with
no sensor taken as known (`fit_poses`).

What the motion cannot say, whatever the data. The size: every
position scaled, with the rotations scaled the other way, reads the
same. The mirror image: every position reflected through a point, with
the sensors' axes kept and the rotations reversed, reads the same. With no
sensor of three axes, a fourth: every axis reversed at once, with the whole
motion reversed, reads the same, and only a sensor's X, Y and Z being
right-handed says which it is. And where a sensor with one axis sits along that axis, since sliding it
along its own line changes nothing it reads. `place` takes the size and
the image from a geometry that already holds some of the nodes, or from
a length, once the fit is done, and says what was left open.

All six rigid motions must be in the data to place the sensors well. One
test that shakes along one axis rarely has them; several tests together
can, and are pooled: their co-spectra are summed, so each adds the
motions it excited.

Where six motions do not stand clear of the rest, the sensors are placed
on the six strongest anyway (`fit_weak`), each motion counted by its
amplitude, so the directions rest on the strong motions and the positions
on the weak. Whether the positions are worth anything is read from the
three weaker motions themselves: where they are rigid motion of the
layout fitted, they are the body turning, and the positions rest on them;
where they are not, they are what the structure does besides, and the
layout is said not to be relied on. Three tests of one drive each,
their rotation in step with their translation, are the second case
whatever the estimator: to first order such data gives the positions
only up to a stretch of the whole layout.

Tests on a table that only translates hold three motions, not six. Then
every channel reads d . a0(t) and nothing of r: the data says how each
sensor is turned and not where it is. `recover_orientations` reads the
directions alone (`fit_directions`). They come out in a frame of their
own, and `turn` sets them in the frame of a geometry that holds the nodes,
against the coordinate systems it gives them, and says which channels do
not read the way it has them.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
from scipy import fft as scipy_fft
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation

from .data import parse_dof
from .fem import blas_threads
from .ranges import low_to_high

#: the rigid motions of a body
MOTIONS = 6
#: its translations, which alone turn the sensors without placing them
TRANSLATIONS = 3
#: the quantities a rigid motion is read in; one of them at a time, since a
#: velocity and an acceleration of one motion differ by a factor that changes
#: across the band
QUANTITIES = ('acceleration', 'velocity', 'displacement')
#: how far a motion must stand above the next, in amplitude, to be counted
CLEAR = 5.0
#: the candidate bands the default band is chosen among: the fewest lines that hold this
#: many spectra, lines times frames, which a count of motions is steady on. Frames of a
#: second or so are then read a line or a few at a time, so the band can end close under
#: the first mode, and a record read as one frame in bands of that many lines
BAND_SPECTRA = 160
#: and no more bands than this, for the time they take: they are widened to hold more
#: lines where there would be. A count that is reached at a few hertz a band throws away
#: the low frequencies the rigid motion is read in
MOST_BANDS = 2048
#: how many bands above the lowest that moves the rigid band may start
REACH = 3
#: the parts a band is cut into to take its subspace to zero frequency, and
#: the lines each needs
SUB_BANDS = 6
SUB_BAND_LINES = 4
#: a channel with this little of the strongest channel's mean square does not move
DEAD = 1e-12
#: a direction of a fit's steps that changes what is fitted by less than this share of what
#: the strongest does, squares of both, changes nothing: over the rounding of an eigenvalue
NULL = 1e-12
#: a random start that ends this close to the measured subspace has found the layout, where
#: the motions hold `CERTAIN_SPARE` times the numbers fitted. With fewer a wrong layout can come
#: this close, and another start must end there too
GOOD_MISFIT = 0.01
CERTAIN_SPARE = 2.0
#: a fit further than this from the measured subspace is warned of
POOR_MISFIT = 0.05
#: how many sensors a poor fit is looked into by releasing, at most
MOST_RELEASED = 3
#: two channels are axes of one sensor when their directions are within this of a right
#: angle, degrees, and their lines pass this close, as a part of the layout's size
SQUARE = 5.0
MEETING = 0.03
#: a band holds the motions a run of bands started with while the largest sine between
#: the two subspaces is under this
SAME = 0.1
#: the same for six motions: a motion that stands just `CLEAR` times above the noise is
#: tilted by about this, and more is the bending taking the place of one of the six
SAME_SIX = 1.0 / CLEAR
#: three motions that sensors which only translate leave this much of unexplained are
#: not the three translations
NOT_TRANSLATIONS = 0.15
#: a channel within this of its direction in a known geometry agrees with it, degrees
AGREES = 15.0
#: a known geometry's coordinate systems are taken as good to this, degrees, where the turn onto
#: it is weighed between them and its nodes' positions
MOUNTED = 2.0
#: the pairs of one-axis sensors tried for the turn onto a known geometry, at most
PAIRS = 60
#: random starts tried, at most. One in three finds the layout of a few tri-axial sensors, one
#: in ten that of thirty, and one in twenty that of one tri-axial sensor and six of two axes,
#: so this many miss the last once in a hundred data sets
STARTS = 96
#: the search ends sooner when this many starts have ended in the best layout found, their
#: misfits within `ALIKE` of each other
AGREEING = 3
ALIKE = 0.005
#: and at least this many were tried. With three to five sensors one wrong layout can take as
#: many of the starts as the right one, a third of them, so a few that agree say nothing yet
LEAST_STARTS = 24
#: the steps a random start is given
START_STEPS = 40
#: random starts tried with one sensor released, and with every channel a sensor of its own
RELEASE_STARTS = 24
FREE_STARTS = 32
#: the numbers the six motions hold must be this many times the ones fitted for sensors
#: released into their channels to say anything: with fewer they fit whatever the data is
RELEASE_SPARE = 1.1

#: the share of the three weaker motions a layout must give back as rigid motion for its
#: positions to rest on them
WEAK_RIGID = 0.98
#: positions expected to be further off than this part of the distance between the two
#: farthest sensors are warned of
POOR_POSITION = 0.02
#: a known node further than this part of that distance from where the data puts its sensor is
#: named, and the result is not relied on: a position typed wrong, or one left at 0, 0, 0, is
#: this far off, and so is a layout the data places badly
WRONG_POSITION = 0.10
#: the numbers the weaker motions hold must be this many times the positions fitted to
#: them, or a layout fits whatever they are
WEAK_SPARE = 2.0
#: random starts of a fit to motions that do not stand clear, at most and at least: each is
#: fitted twice
WEAK_STARTS = 48
LEAST_WEAK_STARTS = 12
#: what `turn` says of the sensors a known geometry does not hold
_NO_PLACE = 'not in the known geometry, so turned and not placed'


class NotClear(ValueError):
    """A refusal that the motions do not stand clear as they must, with
    the evidence it was judged on, so it can be drawn: `bands` the
    candidate bands' edges, Hz, `values` (bands, k) the amplitudes of the
    strongest motions in each, largest first, `band` the band the message
    names (None when it names none), `count` how many motions did
    stand clear and were looked into (three, or none), and `spacing` the
    lines' spacing, Hz, which a band's edges are taken midway between
    (`line_edges`)."""

    def __init__(self, message: str, bands: np.ndarray, values: np.ndarray,
                 band: tuple[float, float] | None = None, count: int = 0,
                 spacing: float = 0.0) -> None:
        super().__init__(message)
        self.bands: np.ndarray = bands
        self.values: np.ndarray = values
        self.band: tuple[float, float] | None = band
        self.count: int = count
        self.spacing: float = spacing


@dataclass(frozen=True)
class Channel:
    """One channel that reads a translation: its record's identity
    (`TimeHistory.channel_key`), its node, which of the node's axes it
    is along (0 X, 1 Y, 2 Z) and its sign."""

    key: tuple[str, str, str | None]
    node: int
    axis: int
    sign: float

    @property
    def dof(self) -> str:
        """Its DOF as its record names it, '12Y-'."""
        return self.key[0]


@dataclass(frozen=True)
class Motion:
    """The rigid motion found in the data: `basis` (channels, 6), the
    orthonormal directions the channels move in together in `band`, Hz,
    or (channels, 3) when only three motions stand clear, which are
    taken as the three translations. `bands` are the candidate bands'
    edges, Hz, and `values` (bands, k) the amplitudes of the strongest
    motions in each, largest first, the evidence the band was chosen on.
    `notes` say what was left out or could not be done, and `without_six`
    why six motions do not stand clear, '' when they do. Where six were
    read all the same, `six` (channels, 6) are those, strongest first,
    and `weights` their amplitudes, for the fit that places the sensors
    on them anyway (`fit_weak`). `spacing` is the spacing, Hz, of the
    lines of the history whose lines are farthest apart, which the band's
    edges lie midway between (`line_edges`)."""

    channels: tuple[Channel, ...]
    basis: np.ndarray
    band: tuple[float, float]
    bands: np.ndarray
    values: np.ndarray
    lines: int
    notes: tuple[str, ...] = ()
    without_six: str = ''
    six: np.ndarray | None = None
    weights: np.ndarray | None = None
    spacing: float = 0.0

    @property
    def count(self) -> int:
        """How many motions were read: six, or three."""
        return int(self.basis.shape[1])


@dataclass(frozen=True)
class Sensor:
    """One sensor recovered: its node, the axes it measures (0 X, 1 Y,
    2 Z), `frame` (3, 3) whose rows are its X, Y and Z in the global
    system, and its position. A sensor with one axis is somewhere on the
    line through `position` along that axis, and the two axes it does
    not measure are any two that complete the frame. A sensor that was
    turned and not placed has no position: it is not a number."""

    node: int
    axes: tuple[int, ...]
    frame: np.ndarray
    position: np.ndarray
    #: the part of its channels' rigid motion the fit leaves unexplained
    misfit: float = 0.0
    #: the axes whose channel reads along minus the frame's axis: a sensor whose X, Y and Z
    #: are a left-handed set as labeled is given a right-handed frame with its Z reversed
    reversed: tuple[int, ...] = ()
    #: what is wrong with its DOFs as labeled, in a few words; '' when nothing was found
    note: str = ''
    #: how far its position is expected to be off, one standard error in the position's
    #: unit, across its axis for a sensor of one (`_expected_errors`); None for a sensor
    #: that is at its node, has no position, or was placed as a guess
    error: float | None = None

    @property
    def slides(self) -> bool:
        """Whether its place along its own axis is open."""
        return len(self.axes) == 1

    @property
    def placed(self) -> bool:
        """Whether it has a position."""
        return bool(np.isfinite(self.position).all())

    def reads_along(self, axis: int, sign: float = 1.0) -> np.ndarray:
        """The direction a channel on `axis` with `sign` reads along, as
        the data has it, which for a reversed axis is against the frame."""
        return (-sign if axis in self.reversed else sign) * self.frame[axis]


@dataclass(frozen=True)
class Recovered:
    """The sensors recovered from a rigid motion. Positions are in
    `length_unit`, or in no unit when it is None, the two sensors of two
    axes or more that are farthest apart (`span_nodes`) then one apart.
    `misfit` is the part of the measured motion the sensors as placed do
    not explain, 0 to 1. `image_open` says the mirror image fits the
    data as well and nothing chose between them. `left_out` are the DOFs
    of channels that do not measure where their node's other channels do,
    which are not part of any sensor here.

    `turned_only` says the data held the three translations and no
    rotation, so the sensors are turned and not placed: a sensor has a
    position only where `turn` took it from a known geometry. `off` is
    then how far each channel reads from its direction in that geometry,
    degrees by DOF, and `agree` how many of the channels compared read
    within `AGREES` of it, and how many were compared.

    `unclear` says six motions did not stand clear and the sensors were
    placed on the six strongest anyway, with why; `weak_rigid` is then
    how much of the three weaker motions is rigid motion of the layout,
    and `relied` whether the positions rest on that or are a guess. It is
    False as well where the data puts a sensor far from its position in
    the known geometry (`hold`).

    `framed` says the sensors are in the frame of a known geometry, at
    its size: `place` moved them onto three of its nodes that are not in
    a line, or `turn` put them at its nodes. Until then they are in a
    frame of their own, and nothing else is in it with them."""

    sensors: tuple[Sensor, ...]
    motion: Motion
    misfit: float
    starts: int
    length_unit: str | None = None
    image_open: bool = True
    span_nodes: tuple[int, int] | None = None
    notes: tuple[str, ...] = field(default=())
    left_out: tuple[str, ...] = ()
    turned_only: bool = False
    off: Mapping[str, float] = field(default_factory=dict)
    agree: tuple[int, int] | None = None
    framed: bool = False
    #: why six motions did not stand clear, when the sensors were placed on the six
    #: strongest anyway (`fit_weak`); '' when six stood clear, or three were read
    unclear: str = ''
    #: then the share of the three weaker motions the layout gives back as rigid motion,
    #: and whether the positions rest on them or are not to be relied on
    weak_rigid: float | None = None
    relied: bool = True
    #: how far each one-axis sensor was slid along its axis from where the fit put it
    #: (`slide`), by node, in the positions' unit
    slid: Mapping[int, float] = field(default_factory=dict)
    #: the nodes of the sensors a known geometry holds, kept as it has them: at its node, and
    #: measured in the coordinate system it measures that node in where that is cartesian
    #: (`hold`)
    held: tuple[int, ...] = ()
    #: how far from its node the data puts each of those, by node, in the positions' unit
    from_node: Mapping[int, float] = field(default_factory=dict)
    #: whether every axis of every sensor reversed at once fits the data as well and nothing
    #: chose between the two: there is no sensor of three axes and no known axes. Of
    #: sensors that were turned and not placed, `image_open` says it
    sense_open: bool = False
    #: whether the sensors' `error` is read from fewer than twelve channels, so it may be
    #: several times too small
    errors_rough: bool = False

    @property
    def position_error(self) -> float | None:
        """How far a sensor's position is expected to be off, the median of
        the sensors that have one (`Sensor.error`), or None."""
        errors = [one.error for one in self.sensors if one.error is not None]
        return float(np.median(errors)) if errors else None

    def sensor(self, node: int) -> Sensor:
        """The sensor at `node`."""
        return next(one for one in self.sensors if one.node == node)

    def reads_along(self, channel: Channel) -> np.ndarray | None:
        """The direction `channel` reads along, or None for a channel
        that was left out of its node's sensor."""
        if channel.dof in self.left_out:
            return None
        one = next((one for one in self.sensors if one.node == channel.node), None)
        return None if one is None else one.reads_along(channel.axis, channel.sign)


# ---- the channels ---------------------------------------------------------


def motion_channels(history: Any, records: Sequence[int] | None = None
                    ) -> tuple[list[Channel], list[str]]:
    """The channels of `history` that read a translation, in record order,
    and what was left out, in words.

    A record is a channel here when its DOF names a node and one of X, Y
    and Z, and its quantity is an acceleration, a velocity or a
    displacement with its unit declared. Records of other quantities
    (forces, strains) are left out with a count; a rotation, a record
    with no node and a record with no unit are left out by name.

    Raises
    ------
    ValueError
        If the channels are of more than one quantity, or two channels
        claim one axis of one node.
    """
    rows = range(len(history.response_dof)) if records is None else [int(r) for r in records]
    found: dict[tuple, Channel] = {}
    notes: list[str] = []
    other = 0
    for row in rows:
        key = history.channel_key(row)
        if key in found:
            continue
        dof, dimension, hint = key
        node, direction = parse_dof(dof)
        if dimension not in QUANTITIES:
            if dimension == 'unknown' and hint in QUANTITIES:
                notes.append(f'{dof} is left out: its unit is not declared')
            else:
                other += 1
            continue
        letters = direction.rstrip('+-')
        if node is None or letters not in ('X', 'Y', 'Z'):
            notes.append(f'{dof} is left out: '
                         + ('it names no node' if node is None else 'it is not a translation'))
            continue
        found[key] = Channel(key, node, 'XYZ'.index(letters), -1.0 if direction.endswith('-') else 1.0)
    if other:
        notes.append(f'{other} record{"s" * (other != 1)} of other quantities left out')
    channels = list(found.values())
    quantities = sorted({channel.key[1] for channel in channels})
    if len(quantities) > 1:
        raise ValueError(f'the channels are {" and ".join(quantities)}; a rigid motion is read '
                         'in one quantity: pick the records of one')
    taken: dict[tuple[int, int], Channel] = {}
    for channel in channels:
        twin = taken.setdefault((channel.node, channel.axis), channel)
        if twin is not channel:
            raise ValueError(f'{twin.dof} and {channel.dof} are both the {"XYZ"[channel.axis]} '
                             f'axis of node {channel.node}; pick one of them')
    return channels, notes


def _sensors_of(channels: Sequence[Channel]) -> dict[int, list[tuple[int, int, float]]]:
    """{node: [(channel row, axis, sign), ...]}, nodes in first-seen order."""
    out: dict[int, list[tuple[int, int, float]]] = {}
    for row, channel in enumerate(channels):
        out.setdefault(channel.node, []).append((row, channel.axis, channel.sign))
    return out


# ---- the motion -----------------------------------------------------------


def _band_lines(history: Any, channels: Sequence[Channel], averaging: Any
                ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(frequencies, one-sided scale, lines (channels, frames, lines)) of
    the channels' frames, cut and windowed as a PSD's are."""
    keys = [channel.key for channel in channels]
    frequencies, scale, groups = history._spectral_frame(averaging, channels=set(keys))
    counts = {len(groups[key]) for key in keys}
    if len(counts) > 1:
        raise ValueError('the channels hold different numbers of captures, so they cannot be '
                         'read against each other')
    stacked = np.array([groups[key] for key in keys])
    if not np.isfinite(stacked).all():
        bad = next(key[0] for key in keys if not np.isfinite(groups[key]).all())
        raise ValueError(f'{bad} holds a sample that is not a number')
    return frequencies, scale, scipy_fft.rfft(stacked, axis=2, workers=-1)


class _Pool:
    """The co-spectra of several histories, summed band by band."""

    def __init__(self, histories: Sequence[Any], channels: Sequence[Channel],
                 averagings: Sequence[Any]) -> None:
        self.parts: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = [
            _band_lines(history, channels, averaging)
            for history, averaging in zip(histories, averagings, strict=True)]
        #: the coarsest line spacing and the lowest top line among the histories
        self.spacing: float = max(float(freq[1] - freq[0]) for freq, _s, _x in self.parts)
        self.top: float = min(float(freq[-1]) for freq, _s, _x in self.parts)
        self.frames: int = sum(lines.shape[1] for _f, _s, lines in self.parts)
        #: the frames of the history with the fewest
        self.fewest: int = min(lines.shape[1] for _f, _s, lines in self.parts)

    def lines_in(self, low: float, high: float) -> int:
        """The lines of the history with the fewest in [low, high), the
        line at 0 left out as `cospectrum` leaves it out."""
        return min(int(np.count_nonzero((freq[1:] >= low) & (freq[1:] < high)))
                   for freq, _s, _x in self.parts)

    def cospectrum(self, low: float, high: float) -> np.ndarray:
        """The channels' co-spectrum summed over the lines of [low, high)
        and averaged over every frame of every history, so a longer test
        counts for more: the real part of the cross-spectral matrix,
        which a rigid motion leaves of rank six however its six parts are
        phased. Its diagonal is each channel's mean square in the band."""
        count = self.parts[0][2].shape[0]
        out = np.zeros((count, count))
        for freq, scale, lines in self.parts:
            # the lines are in order, so the band is a run of them: found, not searched for
            # among every line, since there is a band for every few lines of a long record
            first, last = np.searchsorted(freq, [low, high])
            first = max(int(first), 1)
            if last <= first:
                continue
            keep = slice(first, int(last))
            cut = lines[:, :, keep] * np.sqrt(scale[keep] * (freq[1] - freq[0]))
            flat = cut.reshape(count, -1)
            out += np.real(flat.conj() @ flat.T)
        return out / self.frames


def _amplitudes(cospectrum: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The motions of a co-spectrum: amplitudes, largest first, and the
    directions as columns."""
    value, vector = np.linalg.eigh(cospectrum)
    order = np.argsort(value)[::-1]
    return np.sqrt(np.maximum(value[order], 0.0)), vector[:, order]


def clear_motions(values: np.ndarray) -> int:
    """How many motions stand clear in one band's amplitudes: the most,
    up to six, that are each `CLEAR` times the seventh strongest, or,
    with fewer than six, the count above the widest gap."""
    values = np.asarray(values, dtype=float)
    if len(values) <= MOTIONS or values[0] <= 0:
        return 0
    floor = values[MOTIONS]
    if values[MOTIONS - 1] >= CLEAR * floor and floor >= 0:
        return MOTIONS
    for count in range(MOTIONS - 1, 0, -1):
        if values[count - 1] >= CLEAR * values[count]:
            return count
    return 0


def line_edges(low: float, high: float, spacing: float) -> tuple[float, float]:
    """A band's edges, each taken to the nearest point midway between two
    lines `spacing` apart, so no line lies on an edge and the band holds
    whole lines. A band reads the lines in [low, high), and any edge
    between the same two lines reads the same ones, so the band moved this
    way reads the lines it read before: an edge on a line goes to the
    point below it, which keeps that line in a band it starts and out of
    one it ends. No edge goes below midway between the lines at 0 and at
    `spacing`. A band that holds no line gives two equal edges."""
    def edge(x: float) -> float:
        # just below the first line at or above x
        return (max(int(np.ceil(x / spacing)), 1) - 0.5) * spacing
    return edge(low), edge(high)


def _candidate_bands(pool: _Pool) -> np.ndarray:
    """The edges of bands of the fewest lines that hold `BAND_SPECTRA`
    spectra in the history with the fewest frames, of the history whose
    lines are farthest apart, from its second line to half the lowest top
    line; of more lines each where that would be more than `MOST_BANDS`
    bands. An edge lies midway between two lines, so no line is on one."""
    lowest = 1.5 * pool.spacing
    span = pool.top / 2 - lowest
    lines = max(int(np.ceil(BAND_SPECTRA / pool.fewest)),
                int(np.ceil(span / pool.spacing / MOST_BANDS)))
    width = lines * pool.spacing
    return lowest + width * np.arange(max(int(np.floor(span / width)), 0) + 1)


@dataclass(frozen=True)
class MotionBands:
    """The motions of a history band by band, the evidence a band of rigid
    motion is read on: `bands` the candidate bands' edges, Hz, `values`
    (bands, k) the amplitudes of the strongest motions in each, largest
    first, `spacing` the lines' spacing, Hz, `band` the band the rule of
    `rigid_motion` chooses, and `clear` how many motions stand clear in
    it: six, three where only the translations do, or none where no run
    of bands holds either and it is the lowest the data moves in."""

    bands: np.ndarray
    values: np.ndarray
    spacing: float
    band: tuple[float, float]
    clear: int


def _in_bands(pool: _Pool, count: int) -> tuple[np.ndarray, list, np.ndarray]:
    """The candidate bands' edges, each band's motions (`_amplitudes`), and
    the amplitudes of its strongest `MOTIONS` + 2 of the `count` channels'."""
    edges = _candidate_bands(pool)
    shown = min(count, MOTIONS + 2)
    found = [_amplitudes(pool.cospectrum(low, high)) for low, high in itertools.pairwise(edges)]
    values = np.array([amplitudes[:shown] for amplitudes, _v in found]).reshape(-1, shown)
    return edges, found, values


def _rule_band(edges: np.ndarray, found: list, values: np.ndarray, histories: int,
               spacing: float, turned: bool) -> tuple[tuple[float, float], int, str]:
    """The band `rigid_motion` reads when none is given, how many motions
    stand clear in it (six, three, or none), and with three why six do
    not."""
    try:
        return _clear_band(edges, values, [vectors[:, :MOTIONS] for _a, vectors in found],
                           histories), MOTIONS, ''
    except NotClear as six:
        translating = _translating_band(
            edges, values, [vectors[:, :TRANSLATIONS] for _a, vectors in found]
        ) if turned else None
        if translating is None:
            return _lowest_band(edges, values, spacing), 0, ''
        return translating, TRANSLATIONS, str(six)


def motion_bands(history: Any, channels: Sequence[Channel], averaging: Any = None
                 ) -> MotionBands:
    """The motions of `channels` of one history band by band, and the band
    the rigid motion is read in, as `rigid_motion` chooses it with no band
    given. Nothing is refused for a channel that does not move or for too
    few channels: the amplitudes are drawn whatever they say.

    Raises
    ------
    ValueError
        If the record is too short to hold a band of lines, or a channel
        holds a sample that is not a number.
    """
    pool = _Pool([history], channels, [averaging])
    edges, found, values = _in_bands(pool, len(channels))
    band, clear, _why = _rule_band(edges, found, values, 1, pool.spacing, True)
    return MotionBands(edges, values, pool.spacing, band, clear)


def rigid_motion(histories: Sequence[Any], band: tuple[float, float] | None = None, *,
                 records: Sequence[Sequence[int] | None] | None = None,
                 averagings: Sequence[Any] | None = None, turned: bool = True) -> Motion:
    """The rigid motion in the low band of one or several time histories.

    Every history must hold the same channels (`motion_channels`); their
    co-spectra are summed, so tests that each shake the structure another
    way together give the motions none has alone. The frames are each
    history's own averaging, or `averagings` where given.

    With no `band`, it is the lowest run of bands of `BAND_SPECTRA`
    spectra in which six motions stand `CLEAR` times above the
    seventh and stay the same six, read from the singular values of the
    channels' spectra band by band (`Motion.values`): below it the
    excitation has not started, and above it the structure bends. Where
    there is no such run it is, with `turned`, the one in which three
    stand clear of the fourth and stay the same three, read as the three
    translations. Failing that, and without `turned`, it is the lowest
    bands the data moves in, where the bending is least, with six motions
    read all the same and `Motion.without_six` saying they do not stand
    clear. A band that is given is read as it is, in the same three ways.
    The
    subspace is then taken to zero frequency: a bending structure adds a
    part that grows as the frequency squared, so the subspace of each of
    `SUB_BANDS` parts of the band is fitted against the square of its
    frequency and read at zero.

    Raises
    ------
    ValueError
        If there is no history, the histories hold different channels,
        there are fewer than seven channels, the record is too short to
        hold a band of lines, the band holds no lines, or a channel does
        not move in it.
    """
    histories = list(histories)
    if not histories:
        raise ValueError('no time history to read')
    picks = list(records) if records is not None else [None] * len(histories)
    listed = [motion_channels(history, pick) for history, pick in zip(histories, picks, strict=True)]
    channels, notes = listed[0]
    for position, (theirs, _said) in enumerate(listed[1:], start=2):
        ours, other = {c.key for c in channels}, {c.key for c in theirs}
        if ours != other:
            odd = min(ours ^ other)[0]
            raise ValueError(f'the histories hold different channels: {odd} is in one and not in '
                             f'history {position}; pick histories of one set of sensors')
    if len(channels) <= MOTIONS:
        raise ValueError(f'{len(channels)} channel{"s" * (len(channels) != 1)} of translation; '
                         'at least seven are needed to tell six rigid motions from the rest')
    pool = _Pool(histories, channels, list(averagings) if averagings is not None
                 else [None] * len(histories))
    edges, found, values = _in_bands(pool, len(channels))
    given = band is not None
    count, without_six = MOTIONS, ''
    if band is None:
        band, clear, why = _rule_band(edges, found, values, len(histories), pool.spacing, turned)
        if clear == TRANSLATIONS:
            count, without_six = TRANSLATIONS, why
    low, high = float(band[0]), float(band[1])
    if not 0 <= low < high:
        raise ValueError(f'a band runs from a lower frequency to a higher one, not {low:g} to '
                         f'{high:g} Hz')
    lines = pool.lines_in(low, high)
    if lines < 1:
        raise ValueError(f'no line of the spectra lies in {low:g} to {high:g} Hz; the lines are '
                         f'{pool.spacing:g} Hz apart and reach {pool.top:g} Hz')
    # the bands the rule chooses lie between lines already; a band that was given is read
    # on the same lines, so its edges are where a line ends and do not claim a precision
    # the lines do not have
    low, high = line_edges(low, high, pool.spacing)
    together = pool.cospectrum(low, high)
    power = np.diag(together)
    if not power.max() > 0:
        raise ValueError(f'the channels do not move in {low:g} to {high:g} Hz')
    still = [channel.dof for channel, level in zip(channels, power, strict=True)
             if level <= DEAD * power.max()]
    if still:
        raise ValueError(f'{", ".join(still[:4])}{" and others" * (len(still) > 4)} '
                         f'do{"es" * (len(still) == 1)} not move in {low:g} to {high:g} Hz: a '
                         'dead channel cannot be placed; pick the records without it')
    # a band the rule chose was judged a few lines at a time already. One that was
    # given is judged at its low end, where the bending the rest of it holds is least and
    # is taken out afterwards (`_at_zero`)
    parts = min(SUB_BANDS, lines // SUB_BAND_LINES)
    end = low + (high - low) / parts if parts >= 3 else high
    judged = _amplitudes(pool.cospectrum(low, end))[0]
    if count == MOTIONS and clear_motions(judged) < MOTIONS:
        if given and turned and _three_stand(judged):
            without_six, count = _too_few(judged, low, high, len(histories)), TRANSLATIONS
        else:
            without_six = _unclear(judged, low, high)
    notes = list(notes)
    basis = _at_zero(pool, low, high, lines, notes, count)
    six = weights = None
    if without_six and count == MOTIONS:
        # the six motions taken to zero frequency span a subspace and are in no order in
        # it: they are put in the order of what the band holds of each, strongest first,
        # so the first three are the ones the directions rest on
        weights, order = _amplitudes(basis.T @ together @ basis)
        basis = six = basis @ order
    return Motion(tuple(channels), basis, (low, high), edges, values, lines, tuple(notes),
                  without_six, six, weights, pool.spacing)


def _too_few(values: np.ndarray, low: float, high: float, histories: int) -> str:
    """Why a band does not hold the rigid motion, in the numbers it was
    judged by: how far the sixth strongest motion stands above the
    seventh. It does not count the rigid motions, since a bending that
    stands clear of the noise would be counted with them."""
    more = ('' if histories > 1 else
            ' Tests that shake it along other axes can be picked with this one.')
    return (f'{_unclear(values, low, high)} The three translations and the three rotations '
            f'must all be in the data to place the sensors.{more}')


def _unclear(values: np.ndarray, low: float, high: float) -> str:
    """That six motions do not stand clear in a band, by how much."""
    ratio = values[MOTIONS - 1] / values[MOTIONS] if values[MOTIONS] > 0 else np.inf
    return (f'six rigid motions do not stand clear in {low_to_high(low, high):.4g} Hz: the sixth '
            f'strongest motion is {ratio:.1f} times the seventh, and {CLEAR:g} times is needed.')


def _lowest_band(edges: np.ndarray, values: np.ndarray, spacing: float) -> tuple[float, float]:
    """The band read when no run of bands holds six clear motions or three: `REACH` bands
    on from the lowest in which anything stands clear, or from the lowest there is, and
    as many more as hold the lines the bending is taken out with (`_at_zero`)."""
    start = next((k for k, row in enumerate(values) if clear_motions(row)), 0)
    lines = max(round(float(edges[1] - edges[0]) / spacing), 1)
    reach = max(REACH + 1, int(np.ceil(3 * SUB_BAND_LINES / lines)))
    return float(edges[start]), float(edges[min(start + reach, len(edges) - 1)])


def _same_until(stands: Sequence[bool], vectors: Sequence[np.ndarray], first: int, most: float
                ) -> int:
    """The last band of the run from `first` whose motions stand and are
    the ones it started with, within the sine `most`."""
    start = vectors[first]
    last = first
    while last + 1 < len(stands) and stands[last + 1]:
        other = vectors[last + 1]
        if np.linalg.norm(other - start @ (start.T @ other), 2) > most:
            break
        last += 1
    return last


def _clear_band(edges: np.ndarray, values: np.ndarray, vectors: Sequence[np.ndarray],
                histories: int) -> tuple[float, float]:
    """The run of candidate bands with six clear motions that starts where
    the data starts to move; refused, counting the motions there, when
    there is none.

    A rigid motion is what a structure does at its lowest frequencies, and
    its six parts answer the same forces, so they come out of the noise
    together. A band higher up in which six motions happen to stand clear
    among the elastic modes is not it: the run must start within `REACH`
    bands of the lowest one in which anything stands clear.

    Near a mode the bending can grow past a rigid motion and take its
    place among the six, with six still standing clear, so the count does
    not always end the run below the first mode. The run also ends at the
    first band whose six are further than `SAME_SIX` from those of the
    band it started in."""
    counts = [clear_motions(row) for row in values]
    moving = next((k for k, count in enumerate(counts) if count), None)
    if moving is None:
        if not counts:
            raise ValueError('the record is too short to hold a band of lines; lengthen it or '
                             'its frames')
        raise NotClear('no motion stands clear of the noise in any band of the data', edges,
                       values)
    start = counts[moving:moving + REACH + 1]
    if MOTIONS not in start:
        ratios = [row[MOTIONS - 1] / row[MOTIONS] if row[MOTIONS] > 0 else np.inf
                  for row in values[moving:moving + REACH + 1]]
        best = moving + int(np.argmax(ratios))
        raise NotClear(_too_few(values[best], edges[best], edges[best + 1], histories), edges,
                       values, (float(edges[best]), float(edges[best + 1])))
    first = moving + start.index(MOTIONS)
    last = _same_until([count == MOTIONS for count in counts], vectors, first, SAME_SIX)
    return float(edges[first]), float(edges[last + 1])


def _three_stand(values: np.ndarray) -> bool:
    """Whether the three strongest motions of a band stand `CLEAR` times
    above the fourth."""
    return bool(len(values) > TRANSLATIONS and values[TRANSLATIONS - 1] > 0
                and values[TRANSLATIONS - 1] >= CLEAR * values[TRANSLATIONS])


def _translating_band(edges: np.ndarray, values: np.ndarray, vectors: Sequence[np.ndarray]
                      ) -> tuple[float, float] | None:
    """The run of candidate bands in which three motions stand clear of
    the fourth, starting where the data starts to move as `_clear_band`
    has it, or None when there is none.

    Tests of one drive each hold as many motions as there are tests at
    every frequency, bending or not, so a count of motions does not end
    the run where the structure starts to bend. What does is that the
    motions stop being the same ones: the run ends at the first band
    whose three are further than `SAME` from those of the band it
    started in."""
    stands = [_three_stand(row) for row in values]
    moving = next((k for k, row in enumerate(values) if clear_motions(row)), None)
    if moving is None or True not in stands[moving:moving + REACH + 1]:
        return None
    first = moving + stands[moving:moving + REACH + 1].index(True)
    last = _same_until(stands, vectors, first, SAME)
    return float(edges[first]), float(edges[last + 1])


def _at_zero(pool: _Pool, low: float, high: float, lines: int, notes: list[str],
             count: int = MOTIONS) -> np.ndarray:
    """The subspace of the band's `count` strongest motions, taken to
    zero frequency where the band has the lines for it."""
    parts = min(SUB_BANDS, lines // SUB_BAND_LINES)
    if parts < 3:
        notes.append(f'the band holds {lines} line{"s" * (lines != 1)}, too few to take the '
                     'bending out of it: lengthen the frames or widen the band')
        return _amplitudes(pool.cospectrum(low, high))[1][:, :count]
    edges = np.linspace(low, high, parts + 1)
    projectors, squares = [], []
    for a, b in itertools.pairwise(edges):
        vectors = _amplitudes(pool.cospectrum(a, b))[1][:, :count]
        projectors.append(vectors @ vectors.T)
        squares.append((a * a + a * b + b * b) / 3.0)
    design = np.column_stack([np.ones(parts), np.array(squares) / squares[-1]])
    fitted = np.linalg.lstsq(design, np.array(projectors).reshape(parts, -1), rcond=None)[0][0]
    side = projectors[0].shape[0]
    zero = fitted.reshape(side, side)
    return _amplitudes((zero + zero.T) / 2.0)[1][:, :count]


# ---- the sensors ----------------------------------------------------------


def _skew(v: np.ndarray) -> np.ndarray:
    """The matrix of the cross product with `v`, or one for each row."""
    out = np.zeros((*np.shape(v), 3))
    for a, b, c in ((0, 1, 2), (1, 2, 0), (2, 0, 1)):
        out[..., b, a], out[..., a, b] = v[..., c], -v[..., c]
    return out


def _poses_from(lines: np.ndarray, sensors: Mapping[int, list]) -> np.ndarray:
    """A rotation vector and a position per sensor, stacked, from its
    channels' lines: the frame nearest its measured axes and the point
    nearest its lines."""
    # the directions are known up to a reflection; a sensor's X, Y and Z are right-handed
    hand = [np.linalg.det(np.array([sign * lines[row, :3]
                                    for row, _axis, sign in sorted(members, key=lambda m: m[1])]))
            for members in sensors.values() if len(members) == 3]
    if hand and np.median(hand) < 0:
        lines = lines * np.array([1.0, 1.0, -1.0, -1.0, -1.0, 1.0])
    out = []
    for members in sensors.values():
        frame = _frame_of(members, lines[:, :3])
        moments = np.vstack([-_skew(sign * lines[row, :3]) for row, _a, sign in members])
        where = np.linalg.lstsq(moments, np.concatenate([sign * lines[row, 3:]
                                                         for row, _a, sign in members]),
                                rcond=None)[0]
        out.append(np.concatenate([Rotation.from_matrix(frame.T).as_rotvec(), where]))
    return np.concatenate(out)


def _frame_of(members: Sequence[tuple], along: np.ndarray) -> np.ndarray:
    """The right-handed frame, rows X, Y and Z, nearest the directions
    `along` gives a sensor's channels."""
    target = np.zeros((3, 3))
    for row, axis, sign in members:
        target[axis] = sign * along[row]
    if len(members) == 2:
        a, b = (axis for _row, axis, _sign in members)
        target[3 - a - b] = (1.0 if (b - a) % 3 == 1 else -1.0) * np.cross(target[a], target[b])
    if len(members) == 1:
        target = _completed(members[0][1], target[members[0][1]])
    u, _s, vt = np.linalg.svd(target)
    return u @ np.diag([1.0, 1.0, np.linalg.det(u @ vt)]) @ vt


def _completed(axis: int, along: np.ndarray) -> np.ndarray:
    """A right-handed frame, rows X, Y and Z, whose `axis` row is `along`:
    the other two are the global axis least aligned with it laid square
    to it, and what completes the set."""
    z = along / np.linalg.norm(along)
    x = np.eye(3)[int(np.argmin(np.abs(z)))]
    x = x - (x @ z) * z
    x /= np.linalg.norm(x)
    frame = np.zeros((3, 3))
    frame[axis], frame[(axis + 1) % 3], frame[(axis + 2) % 3] = z, x, np.cross(z, x)
    return frame


def _layout(sensors: Mapping[int, list]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Each channel's row, sensor (by place), axis and sign, as arrays."""
    listed = [(row, place, axis, sign) for place, members in enumerate(sensors.values())
              for row, axis, sign in members]
    rows, places, axes, signs = (np.array(column) for column in zip(*listed, strict=True))
    return rows.astype(int), places.astype(int), axes.astype(int), signs.astype(float)


def _lines(poses: np.ndarray, sensors: Mapping[int, list], count: int,
           layout: tuple | None = None) -> np.ndarray:
    """[d, r x d] per channel from the stacked poses."""
    rows, places, axes, signs = layout or _layout(sensors)
    poses = poses.reshape(-1, 6)
    # a rotation matrix's columns are the sensor's axes in the global system
    turned = Rotation.from_rotvec(poses[:, :3]).as_matrix()
    along = signs[:, None] * turned[places, :, axes]
    out = np.zeros((count, MOTIONS))
    out[rows, :3] = along
    out[rows, 3:] = np.cross(poses[places, 3:], along)
    return out


def _refine(basis: np.ndarray, sensors: Mapping[int, list], start: np.ndarray,
            steps: int = 200) -> tuple[np.ndarray, float]:
    """Least squares on the poses: what of the measured subspace does not
    lie in the span of the lines the poses give. Returns the poses and
    the misfit, the part left over, 0 to 1. `steps` bounds the work.

    Moving, turning or scaling the whole layout changes nothing that is
    fitted, nor does sliding a sensor of one axis along it or turning it
    about it, so the derivatives have directions that are exactly null.
    The steps are damped least squares on the exact derivatives with those
    directions dropped. A start of tri-axial sensors then ends in the same
    poses whichever basis the subspace is given in; with sensors of one
    and two axes a few starts still part by the last digits."""
    # not scipy's `lm`: its steps along the null directions were large and set by the last
    # digits of the data, and from nine starts in ten the bases of one subspace ended in
    # different minima. The damping here keeps those steps small, and dropping the directions
    # keeps the layout from drifting along them
    layout = _layout(sensors)
    size = float(np.sqrt(np.mean(start.reshape(-1, 6)[:, 3:] ** 2))) or 1.0
    poses = start.reshape(-1, 6).copy()
    left, derivatives = _spanned(basis, sensors, poses, layout, size)
    cost = float(np.sum(left ** 2))
    damping, growth = None, 2.0
    for _ in range(steps):
        squares, pull = derivatives().squares()
        # not the singular values of the derivatives: with null directions that many, their
        # decomposition does not always converge
        value, along = np.linalg.eigh(squares)
        kept = value > NULL * value[-1]
        value, along = value[kept], along[:, kept]
        toward = along.T @ pull
        if damping is None:
            damping = 1e-2 * value[-1]
        while True:
            step = -(along @ (toward / (value + damping))).reshape(-1, 6)
            small = np.linalg.norm(step) <= 1e-10 * np.linalg.norm(poses)
            moved = np.hstack([(Rotation.from_rotvec(step[:, :3])
                                * Rotation.from_rotvec(poses[:, :3])).as_rotvec(),
                               poses[:, 3:] + step[:, 3:]])
            left_there, derivatives_there = _spanned(basis, sensors, moved, layout, size)
            there = float(np.sum(left_there ** 2))
            if there < cost or small:
                break
            damping *= growth
            growth *= 2.0
        if there >= cost:
            break
        # how much of the fall the derivatives foretold came about sets the damping
        share = damping / (value + damping)
        foretold = float(np.sum((1.0 - share ** 2) * toward ** 2 / value))
        damping *= max(1.0 / 3.0, 1.0 - (2.0 * min((cost - there) / foretold, 1.0) - 1.0) ** 3)
        growth = 2.0
        settled = small or cost - there <= 1e-12 * cost
        poses, left, derivatives, cost = moved, left_there, derivatives_there, there
        if settled:
            break
    return poses.ravel(), float(np.sqrt(cost / MOTIONS))


@dataclass(frozen=True)
class _Spanned:
    """What of a measured subspace the lines of a layout's poses do not
    span, `left` (channels, 6), and what its derivatives are made of. A
    step is a small rotation and a move of each sensor, six numbers. It
    changes the line of each of the sensor's channels by that channel's
    `line` (6, 6), and `left` by two parts: the fitted motions through that
    change, `through`, across `along`, the orthonormal directions the
    lines span; and the change through `inverse`, the lines' own, times
    the channel's row of `left`. The channels here are in the order of
    the sensors, `first` the first of each and `rows` where each is in
    `left`."""

    left: np.ndarray
    along: np.ndarray
    inverse: np.ndarray
    line: np.ndarray
    through: np.ndarray
    first: np.ndarray
    rows: np.ndarray

    def slopes(self) -> np.ndarray:
        """The derivatives: a row per number of `left`, a column per
        number of a step."""
        outside = np.eye(len(self.left)) - self.along @ self.along.T
        lines = self.along @ self.inverse.T
        each = (np.einsum('ic,cma->imca', outside[:, self.rows], self.through)
                + np.einsum('ir,cra,cm->imca', lines, self.line, self.left[self.rows]))
        return -np.add.reduceat(each, self.first, axis=2).reshape(self.left.size, -1)

    def squares(self) -> tuple[np.ndarray, np.ndarray]:
        """The derivatives' products with themselves and with `left`,
        without forming them, which would be most of a fit's work. The two
        parts of a derivative are at right angles, and the second is to
        `left`, so each product is a sum of the parts' own. Across `along`
        is the identity less six directions, so the first part's is a block
        a sensor less a product of thin matrices, and the second's is
        another."""
        sensors = len(self.first)
        across = self.through.transpose(0, 2, 1)

        def thin(factor: np.ndarray, by: np.ndarray) -> np.ndarray:
            each = factor[:, :, :, None] * by[self.rows][:, None, None, :]
            return np.add.reduceat(each, self.first, axis=0).reshape(6 * sensors, -1)

        spanned = thin(across, self.along)
        moved = thin(self.line.transpose(0, 2, 1) @ self.inverse, self.left)
        whole = moved @ moved.T - spanned @ spanned.T
        blocks = np.add.reduceat(across @ self.through, self.first, axis=0)
        one = np.arange(sensors)
        whole.reshape(sensors, 6, sensors, 6)[one, :, one] += blocks
        pull = -np.einsum('cma,cm->ca', self.through, self.left[self.rows])
        return whole, np.add.reduceat(pull, self.first, axis=0).ravel()


def _spanned(basis: np.ndarray, sensors: Mapping[int, list], poses: np.ndarray, layout: tuple,
             size: float) -> tuple[np.ndarray, Callable[[], _Spanned]]:
    """What of `basis` the lines of `poses` (sensors, 6) do not span, and
    a function that works out what its derivatives are made of, which only
    a step that is taken needs."""
    count = basis.shape[0]
    lines = _lines(poses.ravel(), sensors, count, layout)
    # the two halves of a line are a number and a length: brought to one size, or the
    # projection is taken in a badly scaled basis
    lines[:, 3:] /= size
    q, r = np.linalg.qr(lines)
    left = basis - q @ (q.T @ basis)

    def derivatives() -> _Spanned:
        rows, places, _axes, _signs = layout
        inverse = np.linalg.inv(r)
        across = -_skew(lines[rows, :3])
        line = np.zeros((len(rows), MOTIONS, 6))
        line[:, :3, :3] = across
        line[:, 3:, :3] = _skew(poses[places, 3:]) @ across / size
        line[:, 3:, 3:] = across / size
        return _Spanned(left, q, inverse, line, (inverse @ (q.T @ basis)).T @ line,
                        np.flatnonzero(np.diff(places, prepend=-1)), rows)

    return left, derivatives


def _random_start(rng: np.random.Generator, count: int) -> np.ndarray:
    """`count` sensors turned any way and set anywhere."""
    return np.concatenate([np.concatenate([Rotation.random(random_state=rng).as_rotvec(),
                                           rng.standard_normal(3)]) for _ in range(count)])


def _agreeing(misfits: Sequence[float]) -> int:
    """How many starts ended in the best layout found."""
    best = min(misfits)
    return sum(one <= (1.0 + ALIKE) * best + 1e-6 for one in misfits)


def _started(basis: np.ndarray, groups: Mapping[Any, list], rng: np.random.Generator,
             starts: int = STARTS, *, sure: bool = True
             ) -> tuple[np.ndarray, float, int, bool]:
    """A fit of `groups`, every sensor's position and turn at once, from
    random starts: its poses, its misfit, how many starts it took and
    whether they settled on it. It ends at the first start that leaves
    `GOOD_MISFIT` or less, or the second to end there where there are few
    numbers to spare, or when `AGREEING` have ended in the best and
    `LEAST_STARTS` were tried. Without `sure` one good start and any
    `AGREEING` do, for a trial that is judged by whether it fits."""
    twice = sure and not _to_spare(groups, basis.shape[0], CERTAIN_SPARE)
    least = LEAST_STARTS if sure else AGREEING
    tried: list[tuple[float, np.ndarray]] = []
    while len(tried) < starts:
        poses, misfit = _refine(basis, groups, _random_start(rng, len(groups)), START_STEPS)
        tried.append((misfit, poses))
        misfits = [one[0] for one in tried]
        agreeing = _agreeing(misfits)
        if min(misfits) <= GOOD_MISFIT:
            if agreeing >= 1 + twice:
                break
        elif len(tried) >= least and agreeing >= AGREEING:
            break
    misfit, poses = min(tried, key=lambda one: one[0])
    return poses, misfit, len(tried), (misfit <= GOOD_MISFIT
                                       or _agreeing([one[0] for one in tried]) >= AGREEING)


def _left_over(basis: np.ndarray, groups: Mapping[Any, list], poses: np.ndarray) -> np.ndarray:
    """What of each channel's row of the measured subspace the poses'
    lines do not span."""
    fitted = _lines(poses, groups, basis.shape[0])
    size = float(np.sqrt(np.mean(poses.reshape(-1, 6)[:, 3:] ** 2))) or 1.0
    fitted[:, 3:] /= size
    q, _r = np.linalg.qr(fitted)
    return basis - q @ (q.T @ basis)


def _expected_errors(basis: np.ndarray, groups: Mapping[Any, list], poses: np.ndarray
                     ) -> tuple[np.ndarray, bool]:
    """The standard error of each sensor's position, root mean square over
    its directions, in the unit of `poses`: how far what the fit leaves
    unexplained would move it. A sensor of one axis has the error across
    its axis, since its place along it is not fitted, at the point of its
    line nearest the middle of the others, where it is put: a fit can end
    far along the line, where a small turn of it is a large move.

    What is left of each of the six motions is taken as noise of its own
    size, alike on every channel, less the numbers fitted, and carried
    through the derivatives of the fit. The move, turn and size of the
    whole layout are not in it. An error is infinite where there are no
    numbers to spare to read the noise from. Also returns whether there are fewer
    than six channels beyond the six motions, too few to read the noise of
    each motion from: it is then read low, since the fit takes up most of
    it."""
    poses = np.array(poses, dtype=float).reshape(-1, 6)
    count = basis.shape[0]
    slides = np.array([len(members) == 1 for members in groups.values()])
    middle = poses[~slides if not slides.all() else slides, 3:].mean(axis=0)
    for k, members in enumerate(groups.values()):
        if slides[k]:
            along = Rotation.from_rotvec(poses[k, :3]).as_matrix()[:, members[0][1]]
            poses[k, 3:] += ((middle - poses[k, 3:]) @ along) * along
    if count <= MOTIONS:
        return np.full(len(poses), np.inf), True
    size = float(np.sqrt(np.mean(poses[:, 3:] ** 2))) or 1.0
    left, derivatives = _spanned(basis, groups, poses, _layout(groups), size)
    slopes = derivatives().slopes()
    # in one size, or a small layout's positions would pass for directions that change nothing
    units = np.where(np.tile([False] * 3 + [True] * 3, len(poses)), size, 1.0)
    value, along = np.linalg.eigh((slopes * units).T @ (slopes * units))
    kept = value > NULL * value[-1]
    spare = MOTIONS * (count - MOTIONS) - int(np.count_nonzero(kept))
    if spare <= 0:
        return np.full(len(poses), np.inf), True
    noise = left.T @ left * MOTIONS / spare
    moves = (along[:, kept] / value[kept]) @ along[:, kept].T @ (slopes * units).T
    by_motion = moves.reshape(len(moves), count, MOTIONS)
    out = (units ** 2 * np.einsum('kij,jl,kil->k', by_motion, noise, by_motion)
           ).reshape(poses.shape)
    return np.sqrt(np.sum(out[:, 3:], axis=1)), count < 2 * MOTIONS


def _share(left: np.ndarray, basis: np.ndarray, members: Sequence[tuple]) -> float:
    rows = [row for row, _axis, _sign in members]
    whole = float(np.linalg.norm(basis[rows]))
    return float(np.linalg.norm(left[rows]) / whole) if whole else 0.0


def _one_body(lines: np.ndarray, members: Sequence[tuple], size: float) -> list[tuple]:
    """The channels of `members` that are axes of one sensor: the most of
    them whose directions are square to each other (`SQUARE`) and whose
    lines meet (`MEETING` of `size`). Fewer than two is none."""
    def apart(a: tuple, b: tuple) -> tuple[float, float]:
        da, db = lines[a[0], :3], lines[b[0], :3]
        pa, pb = np.cross(da, lines[a[0], 3:]), np.cross(db, lines[b[0], 3:])
        across = np.cross(da, db)
        off = float(np.degrees(np.arcsin(min(1.0, abs(float(da @ db))))))
        length = float(np.linalg.norm(across))
        return off, abs(float((pb - pa) @ across)) / length if length > 1e-9 else np.inf

    pairs = [(a, b) for i, a in enumerate(members) for b in members[i + 1:]]
    scores = {pair: apart(*pair) for pair in pairs}
    fits = [pair for pair, (off, gap) in scores.items() if off <= SQUARE and gap <= MEETING * size]
    if len(fits) == len(pairs):
        return list(members)
    if not fits:
        return []
    return list(min(fits, key=lambda pair: scores[pair][0] / SQUARE + scores[pair][1] / (MEETING * size)))


def _released(groups: Mapping[Any, list], nodes: Sequence[Any]) -> dict[Any, list]:
    """`groups` with each channel of `nodes` a sensor of its own, under (node, axis)."""
    return {inner: inner_members for key, members in groups.items()
            for inner, inner_members in (
                [((key, axis), [(row, axis, sign)]) for row, axis, sign in members]
                if key in nodes else [(key, members)])}


def _to_spare(groups: Mapping[Any, list], count: int, times: float = RELEASE_SPARE) -> bool:
    """Whether the six motions of `count` channels hold enough numbers to
    fit `groups` and still say whether they fit: `times` as many. A line has four numbers
    and a sensor of two axes or more six, less the seven of a move, a
    turn and a size."""
    fitted = sum(6 if len(members) > 1 else 4 for members in groups.values()) - (MOTIONS + 1)
    return MOTIONS * (count - MOTIONS) >= times * fitted


def _not_one_body(basis: np.ndarray, groups: Mapping[int, list], rng: np.random.Generator
                  ) -> tuple[list[int], np.ndarray, int] | None:
    """The nodes whose channels are not the axes of one right-handed
    sensor, read from a fit that takes nothing from the labels: every
    channel is a sensor of its own. Also returns that fit's lines and how
    many starts it took. None where there are too few channels for such a
    fit, or it does not fit."""
    count = basis.shape[0]
    free = _released(groups, list(groups))
    if not _to_spare(free, count):
        return None
    poses, misfit, taken, _settled_on_it = _started(basis, free, rng, FREE_STARTS, sure=False)
    if misfit > GOOD_MISFIT:
        return None
    lines = _lines(poses, free, count)
    places = poses.reshape(-1, 6)[:, 3:]
    size = float(np.sqrt(np.mean(np.sum((places - places.mean(axis=0)) ** 2, axis=1)))) or 1.0
    apart, hands = [], {}
    for node, members in groups.items():
        if len(_one_body(lines, members, size)) < len(members) > 1:
            apart.append(node)
        elif len(members) == 3:
            hands[node] = np.sign(np.linalg.det(np.array(
                [sign * lines[row, :3] for row, _a, sign in sorted(members, key=lambda m: m[1])])))
    # with no sensor of three axes in the fit every direction may be reversed at once: most of
    # the sets of three are taken to be labeled right
    most = 1.0 if sum(hands.values()) >= 0 else -1.0
    apart += [node for node, hand in hands.items() if hand != most]
    return apart, most * lines, taken


def _looked_into(basis: np.ndarray, groups: Mapping[int, list], poses: np.ndarray,
                 rng: np.random.Generator
                 ) -> tuple[dict, np.ndarray, float, set[int], int] | None:
    """A poor fit looked into for DOFs that are labeled wrong.

    A sensor is released by fitting each of its channels as a sensor of
    one axis, bound by nothing its node says of it. The sensors to release
    are read from a fit with every channel released (`_not_one_body`).
    Where that does not say, the sensor the fit explains worst is
    released, then the next, up to `MOST_RELEASED`. When the rest then fit
    to within `GOOD_MISFIT`, the released channels' own lines say what
    they are. Those of one node that are square to each other and meet are
    that sensor after all (`_one_body`): a right-handed set needed only the better start, and a
    left-handed one has an axis reversed or two exchanged, and is fitted
    with its Z reversed. A channel that is not square to the others of
    its node, or does not pass where they meet, is kept apart from them.

    Returns the groups as they were found to be (a channel kept apart
    under (node, axis)), their poses, the misfit, the nodes fitted
    left-handed and the fits it took; None when releasing does not make
    the rest fit, so the DOFs are not what is wrong.
    """
    count = basis.shape[0]
    trial: dict[Any, list] = dict(groups)
    released: list[int] = []
    misfit = np.inf
    tries = 1
    read = _not_one_body(basis, groups, rng)
    if read is not None:
        apart, free_lines, taken = read
        tries += taken
        if 0 < len(apart) <= MOST_RELEASED:
            there = _released(groups, apart)
            at, misfit = _refine(basis, there, _poses_from(free_lines, there))
            if misfit <= GOOD_MISFIT:
                trial, released, poses = there, apart, at
    while misfit > GOOD_MISFIT and len(released) < MOST_RELEASED:
        left = _left_over(basis, trial, poses)
        whole = [(_share(left, basis, members), key) for key, members in trial.items()
                 if isinstance(key, int) and len(members) > 1]
        if not whole:
            return None
        worst = max(whole)[1]
        # the released channels start where their sensor was. A random start is kept only when
        # it fits: while another sensor is still wrong, random starts find layouts that fit the
        # rest better and point the next release at a sound sensor
        carried = np.concatenate([
            np.tile(poses[6 * k:6 * k + 6], len(members) if key == worst else 1)
            for k, (key, members) in enumerate(trial.items())])
        trial = _released(trial, [worst])
        released.append(worst)
        if not _to_spare(trial, count):
            return None
        poses, misfit = _refine(basis, trial, carried)
        tries += 1
        if misfit > GOOD_MISFIT:
            at, found_misfit, taken, _settled_on_it = _started(basis, trial, rng, RELEASE_STARTS,
                                                               sure=False)
            tries += taken
            if found_misfit <= GOOD_MISFIT:
                poses, misfit = at, found_misfit
    if misfit > GOOD_MISFIT:
        return None
    lines = _lines(poses, trial, count)
    places = np.array([poses[6 * k + 3:6 * k + 6] for k, (key, members) in enumerate(trial.items())
                       if isinstance(key, int) and len(members) > 1])
    size = (float(np.sqrt(np.mean(np.sum((places - places.mean(axis=0)) ** 2, axis=1))))
            if len(places) > 1 else 1.0) or 1.0
    found: dict[Any, list] = {}
    left_handed: set[int] = set()
    for node, members in groups.items():
        if node not in released:
            found[node] = members
            continue
        body = _one_body(lines, members, size)
        if len(body) == 3:
            axes = np.array([sign * lines[row, :3]
                             for row, _axis, sign in sorted(body, key=lambda m: m[1])])
            if np.linalg.det(axes) < 0:
                body = [(row, axis, -sign if axis == 2 else sign) for row, axis, sign in body]
                left_handed.add(node)
        if body:
            found[node] = body
        kept = {row for row, _axis, _sign in body}
        for row, axis, sign in members:
            if row not in kept:
                found[node, axis] = [(row, axis, sign)]
    again, misfit = _refine(basis, found, _poses_from(lines, found))
    if misfit > POOR_MISFIT:
        return None
    return found, again, misfit, left_handed, tries


def _label_notes(channels: Sequence[Channel], groups: Mapping[Any, list], poses: np.ndarray,
                 left_handed: set[int]) -> tuple[dict[int, str], list[str], list[str]]:
    """What was found wrong with the DOFs: a few words per node for the
    table, the notes in full, and the DOFs left out of their node."""
    keys = list(groups)
    place = {key: poses[6 * k + 3:6 * k + 6] for k, key in enumerate(keys)}
    along = {key: Rotation.from_rotvec(poses[6 * k:6 * k + 3]).as_matrix().T
             for k, key in enumerate(keys)}
    bodies = [key for key, members in groups.items() if isinstance(key, int) and len(members) > 1]
    centers = np.array([place[key] for key in bodies])
    size = (float(np.sqrt(np.mean(np.sum((centers - centers.mean(axis=0)) ** 2, axis=1))))
            if len(bodies) > 1 else 1.0) or 1.0
    short: dict[int, str] = {}
    notes, left_out = [], []
    for node in sorted(left_handed):
        short[node] = 'left-handed as labeled'
        notes.append(f'sensor {node}: its X, Y and Z are a left-handed set as labeled, so one of '
                     'them is reversed or two are exchanged; the data cannot say which. It is '
                     'placed, and the coordinate system it is given has its Z reversed')
    for key, members in groups.items():
        if isinstance(key, int):
            continue
        node, axis = key
        row = members[0][0]
        dof = channels[row].dof
        left_out.append(dof)
        direction = members[0][2] * along[key][axis]
        nearest, gap = None, np.inf
        for other in bodies:
            away = place[other] - place[key]
            off = float(np.linalg.norm(away - (away @ direction) * direction))
            if other != node and off < gap:
                nearest, gap = other, off
        where = (f'its line passes through sensor {nearest}' if gap <= MEETING * size
                 else 'it measures somewhere else')
        with_it = ' and '.join(channels[r].dof for r, _a, _s in groups.get(node, ()))
        notes.append(f'{dof} does not measure at node {node}'
                     + (f' with {with_it}' if with_it else '') + f': {where}. It is left out')
        short[node] = '; '.join(filter(None, [short.get(node, ''), f'{dof} left out']))
    return short, notes, left_out


# a fit is thousands of steps on matrices of a few sensors. OpenBLAS shares each among all its
# threads, which gains nothing on an idle machine and waits on every busy core of one at work
@blas_threads(1)
def fit_poses(motion: Motion, seed: int = 0) -> Recovered:
    """The sensors whose lines span the rigid motion `motion` found.

    The channels of one node are one sensor: its axes at right angles
    and its lines through one point. The positions and turns of all the
    sensors are fitted together, from up to `STARTS` random starts
    (`_started`), and no sensor's place is used to find another's. A fit
    that leaves more than `POOR_MISFIT` of the motion unexplained is looked
    into for DOFs labeled wrong (`_looked_into`), and what is found is in the notes: a sensor
    whose axes are a left-handed set, and a channel that does not measure
    where its node's others do. A cyclic exchange of a sensor's axes, two
    reversed axes, and the polarity of a sensor of one axis all leave a
    layout that fits, so they are not found.

    The result is in a frame of its own (`_settled`): the first sensor
    with three axes, or else two, gives the global axes, the middle of
    the sensors is the origin, and the two sensors of two axes or more
    farthest apart are one apart.
    """
    groups: Mapping[Any, list] = _sensors_of(motion.channels)
    basis = motion.basis
    rng = np.random.default_rng(seed)
    left_handed: set[int] = set()
    poses, misfit, starts, settled = _started(basis, groups, rng)
    looked = _looked_into(basis, groups, poses, rng) if misfit > POOR_MISFIT else None
    if looked is not None:
        groups, poses, misfit, left_handed, starts = looked
        settled = True
    left = _left_over(basis, groups, poses)
    errors, rough = _expected_errors(basis, groups, poses)
    short, said, left_out = _label_notes(motion.channels, groups, poses, left_handed)
    made = []
    for k, (key, members) in enumerate(groups.items()):
        if not isinstance(key, int):
            continue
        frame = Rotation.from_rotvec(poses[6 * k:6 * k + 3]).as_matrix().T
        made.append(Sensor(key, tuple(sorted(axis for _r, axis, _s in members)), frame,
                           poses[6 * k + 3:6 * k + 6].copy(), _share(left, basis, members),
                           reversed=(2,) if key in left_handed else (),
                           note=short.get(key, ''), error=float(errors[k])))
    for node in dict.fromkeys(channel.node for channel in motion.channels):
        if node not in groups:
            said.append(f'sensor {node}: no two of its channels measure at one place; it is '
                        'left out')
    notes = [*motion.notes, *said]
    if misfit > POOR_MISFIT:
        notes.append(f'{misfit:.0%} of the motion is not explained by rigid sensors: a channel '
                     'may be on a part that moves on its own, its DOF may be wrong, or the '
                     'structure may turn too far (more than a few degrees)')
    elif not settled:
        notes.append(f'{starts} starts did not settle on one layout: the best leaves '
                     f'{misfit:.1%} of the motion unexplained and may not be the right one. '
                     'More sensors of two or three axes would settle it')
    return _settled(Recovered(tuple(made), motion, misfit, starts, notes=tuple(notes),
                              left_out=tuple(left_out), errors_rough=rough))


@blas_threads(1)
def fit_weak(motion: Motion, seed: int = 0) -> Recovered:
    """The sensors placed on six motions that do not stand clear.

    The six strongest motions of the band are fitted as `fit_poses` fits
    six that stand clear, every sensor at once, each motion counted by its
    amplitude: what of `motion.six` times `motion.weights` the lines of
    the poses do not span. The strong motions then settle how the sensors
    are turned, and the weak ones, which are all that holds the rotation
    of a body that mostly translates, where they are. A random start is
    fitted to the six counted alike and then by amplitude, and by
    amplitude from the first, since each reaches the best layout where
    the other does not. Up to `WEAK_STARTS` are tried, until `AGREEING`
    of the fits have ended in the best and `LEAST_WEAK_STARTS` were tried.

    Whether the positions mean anything is read from the three weaker
    motions: the share of them the layout gives back as rigid motion
    (`Recovered.weak_rigid`). At `WEAK_RIGID` or more they are the body
    turning and the positions rest on them. Under it they are mostly what
    the structure does besides, bending or noise, and a layout fitted to
    that is a guess: `Recovered.relied` is False, and the directions are
    off as well, by up to tens of degrees, since they were fitted with the
    positions. `recover_orientations` reads directions from such data. The
    same holds where the weaker motions hold fewer than `WEAK_SPARE`
    numbers a position fitted, since a layout then fits them whatever they
    are.

    A fit that leaves more than `POOR_MISFIT` is looked into for DOFs
    labeled wrong as `fit_poses` does.

    Raises
    ------
    ValueError
        If six motions stand clear in `motion`, which `fit_poses` reads.
    """
    if motion.six is None or motion.weights is None:
        raise ValueError('six motions stand clear, which `fit_poses` reads')
    groups: Mapping[Any, list] = _sensors_of(motion.channels)
    weighted = motion.six * (motion.weights / motion.weights[0])
    # of the size of six motions counted alike, so a misfit is a share of the whole
    weighted *= np.sqrt(MOTIONS) / np.linalg.norm(weighted)
    count = weighted.shape[0]
    rng = np.random.default_rng(seed)
    tried: list[tuple[float, np.ndarray]] = []
    for count_tried in range(1, WEAK_STARTS + 1):
        start = _random_start(rng, len(groups))
        alike = _refine(motion.six, groups, start, START_STEPS)[0]
        tried += [_refine(weighted, groups, one, START_STEPS)[::-1] for one in (alike, start)]
        if (count_tried >= LEAST_WEAK_STARTS
                and _agreeing([one[0] for one in tried]) >= AGREEING):
            break
    misfit, poses = min(tried, key=lambda one: one[0])
    left_handed: set[int] = set()
    looked = _looked_into(weighted, groups, poses, rng) if misfit > POOR_MISFIT else None
    if looked is not None:
        groups, poses, misfit, left_handed, _taken = looked
    left = _left_over(weighted, groups, poses)
    weak = float(np.sum(weighted[:, TRANSLATIONS:] ** 2))
    weak_rigid = (max(0.0, 1.0 - float(np.sum(left[:, TRANSLATIONS:] ** 2)) / weak)
                  if weak > 0 else 0.0)
    fitted = sum(3 if len(members) > 1 else 2 for members in groups.values()) - 4
    enough = TRANSLATIONS * (count - MOTIONS) >= WEAK_SPARE * fitted
    relied = enough and weak_rigid >= WEAK_RIGID
    short, said, left_out = _label_notes(motion.channels, groups, poses, left_handed)
    errors, rough = _expected_errors(weighted, groups, poses) if relied else (None, False)
    made = []
    for k, (key, members) in enumerate(groups.items()):
        if not isinstance(key, int):
            continue
        frame = Rotation.from_rotvec(poses[6 * k:6 * k + 3]).as_matrix().T
        made.append(Sensor(key, tuple(sorted(axis for _r, axis, _s in members)), frame,
                           poses[6 * k + 3:6 * k + 6].copy(), _share(left, weighted, members),
                           reversed=(2,) if key in left_handed else (), note=short.get(key, ''),
                           error=None if errors is None else float(errors[k])))
    if relied:
        said.append('the sensors are placed on the six strongest motions all the same. The '
                    f'three weaker ones are {weak_rigid:.1%} rigid motion of this layout, and '
                    'the positions rest on them')
    else:
        why = (f'the three weaker motions are {weak_rigid:.0%} rigid motion of the layout that '
               'fits them best, so they are mostly what the structure does besides, or a DOF is '
               'labeled wrong'
               if enough else 'there are too few channels to tell whether the three weaker '
               'motions are the body turning')
        said.append(f'the positions and directions are a guess and not to be relied on: {why}. '
                    'Infer Orientations reads the directions alone, and mistakes in the DOFs, from '
                    'tests that hardly turn the structure')
    # why, in its first sentence: what follows it is said of a refusal, and this is not one
    unclear = motion.without_six.split('. The three translations', 1)[0].rstrip('.') + '.'
    return _settled(Recovered(tuple(made), motion, misfit, len(tried),
                              notes=(*motion.notes, *said), left_out=tuple(left_out),
                              unclear=unclear, weak_rigid=weak_rigid, relied=relied,
                              errors_rough=rough))


def _held(sensors: Sequence[Sensor]) -> list[Sensor]:
    """The sensors whose position is a point: two axes or more."""
    return [one for one in sensors if not one.slides]


def _moved(recovered: Recovered, rotation: np.ndarray, scale: float, shift: np.ndarray,
           **changes: Any) -> Recovered:
    """Every sensor at scale * rotation @ position + shift, its axes
    turned with it. A negative scale is the mirror image: the positions
    go through the origin and the axes stay."""
    sensors = tuple(replace(one, position=scale * rotation @ one.position + shift,
                            frame=one.frame @ rotation.T,
                            error=None if one.error is None else abs(scale) * one.error)
                    for one in recovered.sensors)
    return replace(recovered, sensors=sensors, **changes)


def _sense_reversed(recovered: Recovered) -> Recovered:
    """Every channel reading the other way, with the positions as they are:
    the other of the two that fit alike with no sensor of three axes."""
    sensors = []
    for one in recovered.sensors:
        if one.slides:
            axis = one.axes[0]
            frame = _completed(axis, -one.frame[axis])
        else:
            # two axes reversed leave a right-handed frame, the third axis as it was
            frame = one.frame.copy()
            frame[list(one.axes)] *= -1.0
        sensors.append(replace(one, frame=frame))
    return replace(recovered, sensors=tuple(sensors))


def _slid(recovered: Recovered, toward: Mapping[int, np.ndarray] | np.ndarray) -> Recovered:
    """Each sensor of one axis slid along it to the point nearest
    `toward`: one point for all, or a point per node."""
    sensors = []
    for one in recovered.sensors:
        target = toward.get(one.node) if isinstance(toward, Mapping) else toward
        if one.slides and target is not None:
            along = one.frame[one.axes[0]]
            one = replace(one, position=one.position + ((target - one.position) @ along) * along)
        sensors.append(one)
    return replace(recovered, sensors=tuple(sensors))


def slide(recovered: Recovered, along: Mapping[int, float]) -> Recovered:
    """One-axis sensors moved along their own axes.

    Where a sensor of one axis sits along that axis is the one thing the
    motion never gives: sliding it changes nothing it reads. `along` is
    {node: distance}, in the positions' unit, along the direction the
    sensor's channel reads, from where the sensor stands; the distances
    add to any it was slid before (`Recovered.slid`).

    Raises
    ------
    ValueError
        If a node is not a sensor here, has more than one axis, whose
        place the data gives, or has no position, or a distance is not a
        finite number.
    """
    moved = {int(node): float(distance) for node, distance in along.items()}
    known = {one.node: one for one in recovered.sensors}
    for node, distance in moved.items():
        one = known.get(node)
        if one is None:
            raise ValueError(f'node {node} is not one of the sensors')
        if not one.slides:
            raise ValueError(f'sensor {node} has {len(one.axes)} axes, and the data gives its '
                             'place: only a sensor of one axis is slid along it')
        if not one.placed:
            raise ValueError(f'sensor {node} has no position to slide from')
        if not np.isfinite(distance):
            raise ValueError(f'the distance sensor {node} is slid by is not a number')
    sensors = tuple(replace(one, position=one.position + moved[one.node]
                            * one.reads_along(one.axes[0]))
                    if one.node in moved else one for one in recovered.sensors)
    slid = {**recovered.slid}
    for node, distance in moved.items():
        slid[node] = slid.get(node, 0.0) + distance
    return replace(recovered, sensors=sensors, slid=slid)


def nearest_slide(recovered: Recovered, point: Sequence[float]) -> tuple[int, float]:
    """The one-axis sensor whose line passes nearest `point`, and how far
    along its axis it is from there to the place on the line nearest the
    point: what `slide` takes to put the sensor where it was pointed at.

    Raises
    ------
    ValueError
        If no sensor of one axis has a position.
    """
    where = np.asarray(point, dtype=float)
    best: tuple[float, int, float] | None = None
    for one in recovered.sensors:
        if not (one.slides and one.placed):
            continue
        axis = one.reads_along(one.axes[0])
        away = where - one.position
        along = float(away @ axis)
        off = float(np.linalg.norm(away - along * axis))
        if best is None or off < best[0]:
            best = (off, one.node, along)
    if best is None:
        raise ValueError('no sensor of one axis has a position to slide along its axis')
    return best[1], best[2]


def _span(sensors: Sequence[Sensor]) -> tuple[float, tuple[int, int] | None]:
    """The distance between the two sensors farthest apart and their nodes."""
    best, pair = 0.0, None
    for i, a in enumerate(sensors):
        for b in sensors[i + 1:]:
            gap = float(np.linalg.norm(a.position - b.position))
            if gap > best:
                best, pair = gap, (a.node, b.node)
    return best, pair


def _settled(recovered: Recovered) -> Recovered:
    """The fit in a frame that does not depend on where it started."""
    held = _held(recovered.sensors) or list(recovered.sensors)
    first = max(held, key=lambda one: len(one.axes))
    middle = np.mean([one.position for one in held], axis=0)
    out = _moved(recovered, first.frame, 1.0, -first.frame @ middle)
    out = _slid(out, np.zeros(3))
    span, pair = _span(_held(out.sensors) or list(out.sensors))
    if span <= 0:
        raise ValueError('the sensors recovered all lie at one point: the motion does not '
                         'tell them apart')
    # of the two images, the one whose farthest sensor has its largest coordinate positive
    far = max(_held(out.sensors) or list(out.sensors),
              key=lambda one: float(np.linalg.norm(one.position)))
    sign = 1.0 if far.position[int(np.argmax(np.abs(far.position)))] >= 0 else -1.0
    return _moved(out, np.eye(3), sign / span, np.zeros(3), span_nodes=pair,
                  length_unit=None, image_open=True,
                  sense_open=all(len(one.axes) < 3 for one in out.sensors))


def place(recovered: Recovered, *, span: float | None = None,
          known: Mapping[int, Sequence[float]] | None = None,
          frames: Mapping[int, np.ndarray] | None = None,
          length_unit: str | None = None, mirror: bool = False) -> Recovered:
    """The sensors at their size, and in a known geometry's frame where
    one is given.

    `known` is {node: its position} for the nodes already placed. With
    three of them that are not in a line among the sensors of two axes
    or more, the sensors are turned, scaled and moved onto them, and a
    sensor of one axis that is among them is slid along its axis to the
    point nearest its node. With four that are not in a plane the mirror
    image is settled too; with fewer it stays open, and `mirror` takes
    the other one. Two known nodes give the size alone.

    `frames` is {node: (3, 3)}, the X, Y and Z the known geometry measures
    a node in, as rows, for the nodes that say how a sensor there is
    turned. Six motions that stand clear place the sensors well, and the
    positions alone give the turn. On motions that do not (`fit_weak`) the
    positions can be a tenth of the layout off with the directions a
    degree off, and the turn that brings the positions nearest is then
    tens of degrees wrong. So with four known nodes that are not in a
    plane the turn is fitted to both, the positions counted by their
    expected error (`Sensor.error`) and the directions as good to
    `MOUNTED`.

    `span` is the distance between the two sensors farthest apart
    (`Recovered.span_nodes`), for when no node is known.

    Raises
    ------
    ValueError
        If both `span` and `known` are given, `span` is not positive, or
        `known` shares fewer than two nodes with the sensors of two axes
        or more, `mirror` is asked for when the known nodes settle the
        image, or the sensors were turned and not placed, which `turn`
        sets in a known geometry.
    """
    if recovered.turned_only:
        raise ValueError('the sensors were turned by three translations and not placed: there '
                         'is no layout to size or to move onto known nodes')
    out = _moved(recovered, np.eye(3), -1.0, np.zeros(3)) if mirror else recovered
    if span is not None and known is not None:
        raise ValueError('the size comes from a known geometry or from a span, not both')
    if span is not None:
        if not span > 0:
            raise ValueError(f'a span is a length above zero, not {span:g}')
        now, _pair = _span(_held(out.sensors) or list(out.sensors))
        return _moved(out, np.eye(3), span / now, np.zeros(3), length_unit=length_unit)
    if known is None:
        return out
    points = {int(node): np.asarray(xyz, dtype=float) for node, xyz in known.items()}
    shared = [one for one in _held(out.sensors) if one.node in points]
    if len(shared) < 2:
        raise ValueError(f'the known geometry shares {len(shared)} node'
                         f'{"s" * (len(shared) != 1)} with the sensors of two axes or more; two '
                         'give the size and three that are not in a line give the frame')
    found = np.array([one.position for one in shared])
    truth = np.array([points[one.node] for one in shared])
    spread = np.linalg.svd(truth - truth.mean(axis=0), compute_uv=False)
    in_line = len(shared) < 3 or spread[1] < 1e-6 * spread[0]
    flat = in_line or spread[2] < 1e-6 * spread[0]
    if mirror and not flat:
        raise ValueError('the known nodes settle which mirror image it is; there is nothing '
                         'for Mirror to choose')
    if in_line:
        scale = (np.linalg.norm(truth - truth.mean(axis=0))
                 / np.linalg.norm(found - found.mean(axis=0)))
        notes = (*out.notes, ('the known nodes are in a line: they give the size, and the frame '
                 'is the first sensor\'s'))
        return _moved(out, np.eye(3), float(scale), np.zeros(3), length_unit=length_unit,
                      notes=notes)
    along = None
    if frames and out.unclear and out.relied and not out.sense_open and not flat:
        along = _agreeing_directions(out, frames)
    if along is None:
        fits = [_onto(found, truth, sign) for sign in (1.0, -1.0)]
    else:
        error = float(np.median([one.error for one in shared]))
        fits = [_onto(found, truth, sign, error, along) for sign in (1.0, -1.0)]
    # known nodes in a plane fit both images alike, so they do not choose
    pick = 0 if flat or fits[0][3] <= fits[1][3] else 1
    rotation, scale, shift, _miss = fits[pick]
    moved = _moved(out, rotation, scale, shift, length_unit=length_unit, image_open=flat,
                   framed=True)
    return _slid(moved, {node: xyz for node, xyz in points.items()})


def _onto(found: np.ndarray, truth: np.ndarray, sign: float, error: float = 0.0,
          along: tuple[np.ndarray, np.ndarray] | None = None
          ) -> tuple[np.ndarray, float, np.ndarray, float]:
    """The rotation, scale (of `sign`) and shift that take `found` onto
    `truth` in least squares, and what is left. With `along`, unit vectors
    and the ones they should be, the rotation brings those together as
    well: each counted as good to `MOUNTED`, and each position to `error`,
    in the unit of `found`."""
    a = sign * (found - found.mean(axis=0))
    b = truth - truth.mean(axis=0)
    pull = b.T @ a
    if along is not None:
        # both in squares of a turn over how well it is known
        pull = (pull * np.linalg.norm(a) / np.linalg.norm(b) / error ** 2
                + along[1].T @ along[0] / np.radians(MOUNTED) ** 2)
    u, _s, vt = np.linalg.svd(pull)
    rotation = u @ np.diag([1.0, 1.0, np.linalg.det(u @ vt)]) @ vt
    # an image the directions turn the wrong way round has no size: what is left is all of it
    size = max(float(np.sum(b * (a @ rotation.T)) / np.sum(a * a)), 0.0)
    left = float(np.linalg.norm(size * a @ rotation.T - b))
    scale = sign * size
    return rotation, scale, truth.mean(axis=0) - scale * rotation @ found.mean(axis=0), left


def _agreeing_directions(recovered: Recovered, frames: Mapping[int, np.ndarray]
                         ) -> tuple[np.ndarray, np.ndarray] | None:
    """The directions of the channels at the nodes of `frames` and the
    ones the geometry gives them, of those that agree under one turn of
    them all (`_most_agree`), or None where they are not most of them."""
    listed, found, truth = _compared(recovered, frames)
    if len(listed) < 2 or np.linalg.svd(truth, compute_uv=False)[1] < 1e-6:
        return None
    agreeing, rotation, _proper = _most_agree(listed, found, truth, (True,))
    near = _angles(found @ rotation.T, truth) <= AGREES
    return (found[near], truth[near]) if 2 * agreeing >= len(listed) else None


# ---- sensors that are turned and not placed --------------------------------


def _directions_start(basis: np.ndarray, sensors: Mapping[int, list]) -> np.ndarray | None:
    """The direction of every channel from the linear conditions, or
    None when they do not settle them.

    With directions = basis M, a direction is a unit vector and the axes
    of one sensor are at right angles: both are linear in the symmetric
    G = M M'. M follows from G up to a turn and the mirror image."""
    upper = np.triu_indices(TRANSLATIONS)
    rows, ones = [], []
    for members in sensors.values():
        for i, (ri, _ai, _si) in enumerate(members):
            for rj, _aj, _sj in members[i:]:
                m = np.outer(basis[ri], basis[rj])
                m = m + m.T
                m[np.diag_indices(TRANSLATIONS)] /= 2.0
                rows.append(m[upper])
                ones.append(1.0 if ri == rj else 0.0)
    solved, _left, rank, _singular = np.linalg.lstsq(np.array(rows), np.array(ones), rcond=None)
    if rank < len(upper[0]):
        return None
    g = np.zeros((TRANSLATIONS, TRANSLATIONS))
    g[upper] = solved
    value, vector = np.linalg.eigh(g + np.triu(g, 1).T)
    if value[0] <= 0:
        return None
    return basis @ (vector * np.sqrt(value))


def _directions(turns: np.ndarray, layout: tuple, count: int) -> np.ndarray:
    """The direction of every channel from the sensors' rotation vectors."""
    rows, places, axes, signs = layout
    turned = Rotation.from_rotvec(turns.reshape(-1, 3)).as_matrix()
    out = np.zeros((count, TRANSLATIONS))
    out[rows] = signs[:, None] * turned[places, :, axes]
    return out


@dataclass(frozen=True)
class _Turns:
    """A fit of sensors that only translate: the groups as fitted, a
    left-handed set with its Z reversed, their rotation vectors, the
    misfit, what is left of each channel's row, the nodes found
    left-handed, and whether as many sets were of each hand."""

    groups: dict[Any, list]
    turns: np.ndarray
    misfit: float
    left: np.ndarray
    left_handed: frozenset[int]
    tied: bool


def _turned_fit(basis: np.ndarray, groups: Mapping[Any, list]) -> _Turns | None:
    """The rotation of each group of `groups` whose channels' directions
    span the three motions of `basis` best, or None where the channels do
    not settle them. The image is the one in which most sets of three
    axes are right-handed, the first one's when as many are of each hand;
    a set of the other hand is fitted with its Z reversed."""
    count = basis.shape[0]
    along = _directions_start(basis, groups)
    if along is None:
        return None
    triads = {key: float(np.linalg.det(np.array(
        [sign * along[row] for row, _axis, sign in sorted(members, key=lambda m: m[1])])))
        for key, members in groups.items() if len(members) == 3}
    right = sum(hand > 0 for hand in triads.values())
    tied = bool(triads) and 2 * right == len(triads)
    if triads and (2 * right < len(triads) or (tied and next(iter(triads.values())) < 0)):
        along = along * np.array([1.0, 1.0, -1.0])
        triads = {key: -hand for key, hand in triads.items()}
    left_handed = frozenset(key for key, hand in triads.items() if hand < 0)
    fitted = {key: [(row, axis, -sign if axis == 2 and key in left_handed else sign)
                    for row, axis, sign in members] for key, members in groups.items()}
    layout = _layout(fitted)
    start = np.concatenate([Rotation.from_matrix(_frame_of(members, along).T).as_rotvec()
                            for members in fitted.values()])

    def left_over(turns: np.ndarray) -> np.ndarray:
        q, _r = np.linalg.qr(_directions(turns, layout, count))
        return (basis - q @ (q.T @ basis)).ravel()

    fit = least_squares(left_over, start, method='lm', x_scale='jac', max_nfev=200 * len(start))
    return _Turns(fitted, fit.x, float(np.sqrt(2.0 * fit.cost / TRANSLATIONS)),
                  left_over(fit.x).reshape(basis.shape), left_handed, tied)


def _turns_looked_into(channels: Sequence[Channel], basis: np.ndarray, groups: Mapping[int, list],
                       fit: _Turns) -> tuple[_Turns, list[str]] | None:
    """A poor fit of sensors that only translate, looked into for a
    channel that is not an axis of the sensor its DOF puts it in.

    As `_looked_into` does for sensors that are placed: the sensor the
    fit explains worst is released, each of its channels fitted alone,
    up to `MOST_RELEASED` sensors, until the rest fit. The released
    channels of a node that read within `SQUARE` of a right angle to each
    other are that sensor after all, and one that does not is kept apart
    from it under (node, axis). Returns the fit of the groups as found
    and what to say of each channel kept apart; None when releasing does
    not make the rest fit, so the DOFs are not what is wrong.
    """
    trial: dict[Any, list] = dict(groups)
    released: list[int] = []
    for _ in range(MOST_RELEASED):
        whole = [(_share(fit.left, basis, members), key) for key, members in trial.items()
                 if isinstance(key, int) and len(members) > 1]
        if not whole:
            return None
        worst = max(whole)[1]
        trial = {inner: inner_members
                 for key, members in trial.items()
                 for inner, inner_members in (
                     [((key, axis), [(row, axis, sign)]) for row, axis, sign in members]
                     if key == worst else [(key, members)])}
        again = _turned_fit(basis, trial)
        if again is None:
            return None
        fit = again
        released.append(worst)
        if fit.misfit <= POOR_MISFIT:
            break
    if fit.misfit > POOR_MISFIT:
        return None
    along = _directions(fit.turns, _layout(fit.groups), basis.shape[0])

    def off_square(a: tuple, b: tuple) -> float:
        return float(np.degrees(np.arcsin(min(1.0, abs(float(along[a[0]] @ along[b[0]]))))))

    found: dict[Any, list] = {}
    said: list[str] = []
    for node, members in groups.items():
        if node not in released:
            found[node] = members
            continue
        pairs = [(a, b) for i, a in enumerate(members) for b in members[i + 1:]]
        square = [pair for pair in pairs if off_square(*pair) <= SQUARE]
        body = (list(members) if len(square) == len(pairs)
                else list(min(square, key=lambda pair: off_square(*pair))) if square else [])
        if body:
            found[node] = body
        kept = {row for row, _axis, _sign in body}
        for member in members:
            if member[0] in kept:
                continue
            found[node, member[1]] = [member]
            if body:
                said.append(f'{channels[member[0]].dof} does not read at right angles to '
                            f'{" and ".join(channels[other[0]].dof for other in body)}: it is '
                            f'{max(off_square(member, other) for other in body):.0f} degrees '
                            'off square. It is left out')
        if not body:
            said.append(f'sensor {node}: {" and ".join(channels[row].dof for row, _a, _s in members)}'
                        ' do not read at right angles to each other, '
                        f'{max(off_square(*pair) for pair in pairs):.0f} degrees off square, so '
                        'they are not one sensor. It is left out')
    final = _turned_fit(basis, found)
    if final is None or final.misfit > POOR_MISFIT:
        return None
    return final, said


@blas_threads(1)
def fit_directions(motion: Motion) -> Recovered:
    """How each sensor is turned, from three translations.

    A channel along the unit vector d reads d . a0(t) of a body that only
    translates, wherever it is, so its row of the three motions `motion`
    found is d in some basis. The basis is the one in which every
    direction is a unit vector and the axes of one sensor are at right
    angles, found from those conditions as linear ones and then by least
    squares on a rotation per sensor. Nothing places a sensor: every
    position is not a number, and `turn` takes positions from a geometry
    that holds the nodes.

    The directions are known up to one turn of them all and their mirror
    image. The frame is that of the first sensor with the most axes. The
    image is the one in which the sensors of three axes are right-handed
    sets; one of the other hand than most is said to be left-handed as
    labeled and given a frame with its Z reversed. With no sensor of
    three axes the image is open.

    A fit that leaves more than `POOR_MISFIT` unexplained is looked into
    for a channel that is not at right angles to the others of its node
    (`_turns_looked_into`); such a channel is left out of the sensor and
    said. Where a channel is cannot be read from translations, so one
    labeled at another node that happens to be square to its axes is not
    found.

    A rotation the tests excite with their translation, in step with it,
    is read as part of the translation: it tilts each sensor's directions
    by about the rotation's share of the motion across the sensors, and
    leaves about that share unexplained. The exception is a rotation about
    the axis each test moves the structure along, by the same share in each:
    to first order it turns every sensor whole, by the share times how far
    out it is, so it tilts the directions as much and leaves nothing
    unexplained. `misfit` does not bound that one, and only a geometry that
    measures the directions shows it.

    Raises
    ------
    ValueError
        If the directions are not settled by the channels there are, or
        sensors that only translate leave more than `NOT_TRANSLATIONS` of
        the three motions unexplained, so the three are not the
        translations: the message is why six motions were not read, with
        that added.
    """
    groups: Mapping[Any, list] = _sensors_of(motion.channels)
    basis = motion.basis
    fit = _turned_fit(basis, groups)
    if fit is None:
        raise NotClear(f'{motion.without_six} Three motions do stand clear, but the channels '
                       'do not settle how the sensors are turned: they are along too few '
                       'directions', motion.bands, motion.values, motion.band, TRANSLATIONS,
                       motion.spacing)
    said: list[str] = []
    if fit.misfit > POOR_MISFIT:
        looked = _turns_looked_into(motion.channels, basis, groups, fit)
        if looked is not None:
            fit, said = looked
    misfit = fit.misfit
    if misfit > NOT_TRANSLATIONS:
        raise NotClear(f'{motion.without_six} Three motions do stand clear, but sensors that '
                       f'only translate leave {misfit:.0%} of them unexplained, so they are '
                       'not the three translations', motion.bands, motion.values, motion.band,
                       TRANSLATIONS, motion.spacing)
    frames = Rotation.from_rotvec(fit.turns.reshape(-1, 3)).as_matrix().transpose(0, 2, 1)
    bodies = [(frame, key, members) for frame, (key, members)
              in zip(frames, fit.groups.items(), strict=True) if isinstance(key, int)]
    first = max(bodies, key=lambda body: len(body[2]))[0]
    left_out = [motion.channels[members[0][0]].dof for key, members in fit.groups.items()
                if not isinstance(key, int)]
    made = []
    for frame, node, members in bodies:
        share = _share(fit.left, basis, members)
        short = ['left-handed as labeled'] if node in fit.left_handed else []
        short += [f'{dof} left out' for dof in left_out if parse_dof(dof)[0] == node]
        if node in fit.left_handed:
            said.append(
                f'sensor {node}: its X, Y and Z are a left-handed set as labeled, so one of them '
                'is reversed or two are exchanged; the data cannot say which. The coordinate '
                'system it is given has its Z reversed'
                + ('. As many sensors are of each hand, and the first is taken as right-handed'
                   if fit.tied else ''))
        elif share > POOR_MISFIT >= misfit:
            said.append(f'sensor {node}: {share:.0%} of its motion is not explained by a sensor '
                        'that translates with the others: one of its channels may be labeled '
                        'wrong, or it is on a part that moves on its own')
        made.append(Sensor(node, tuple(sorted(axis for _r, axis, _s in members)),
                           frame @ first.T, np.full(3, np.nan), share,
                           reversed=(2,) if node in fit.left_handed else (),
                           note='; '.join(short)))
    notes = [*motion.notes, *said]
    if misfit > POOR_MISFIT:
        notes.append(f'{misfit:.0%} of the motion is not explained by sensors that only '
                     'translate: the tests may turn the structure as they move it, which tilts '
                     f'the directions read by about {np.degrees(misfit):.0f} degrees, or a DOF '
                     'may be wrong')
    return Recovered(tuple(made), motion, misfit, 1, notes=tuple(notes),
                     image_open=not any(len(members) == 3 for _f, _n, members in bodies),
                     left_out=tuple(left_out), turned_only=True)


def _turn_onto(found: np.ndarray, truth: np.ndarray, proper: bool) -> np.ndarray:
    """The rotation, or with `proper` False the reflection, that takes the
    directions `found` nearest `truth`."""
    u, _s, vt = np.linalg.svd(truth.T @ found)
    hand = np.linalg.det(u @ vt)
    return u @ np.diag([1.0, 1.0, hand if proper else -hand]) @ vt


def _angles(found: np.ndarray, truth: np.ndarray) -> np.ndarray:
    """The angle between each pair of unit vectors, degrees."""
    return np.degrees(np.arccos(np.clip(np.sum(found * truth, axis=1), -1.0, 1.0)))


def _carried(frame: np.ndarray, axis: int, along: np.ndarray) -> np.ndarray:
    """`frame` turned the least that brings its `axis` row onto `along`."""
    was = frame[axis]
    about = np.cross(was, along)
    sine, cosine = float(np.linalg.norm(about)), float(was @ along)
    if sine < 1e-9:
        return frame if cosine > 0 else _completed(axis, along)
    turn = Rotation.from_rotvec(about / sine * np.arctan2(sine, cosine)).as_matrix()
    return frame @ turn.T


def _disagreements(listed: Sequence[tuple[Channel, np.ndarray]], angles: np.ndarray,
                   rotation: np.ndarray, frames: Mapping[int, np.ndarray]
                   ) -> tuple[dict[str, float], list[str], dict[int, list[str]]]:
    """How far each channel in `listed` (each with the direction the data
    has it read along) reads from its direction in a geometry that
    measures its node in `frames`, `angles` apart once `rotation` turns
    the data into that geometry's frame: the angle by DOF, a note for
    each channel further than `AGREES`, and those in a few words by node."""
    off = {channel.dof: float(angle) for (channel, _a), angle in zip(listed, angles, strict=True)}
    said: list[str] = []
    short: dict[int, list[str]] = {}
    # a sensor's channels in the order of its axes, whatever order the records are in
    for (channel, along), angle in sorted(zip(listed, angles, strict=True),
                                          key=lambda one: (one[0][0].node, one[0][0].axis)):
        if angle <= AGREES:
            continue
        reads = rotation @ along
        frame = np.asarray(frames[channel.node], dtype=float)
        letter = 'XYZ'[channel.axis]
        if angle >= 180.0 - AGREES:
            said.append(f'{channel.dof} reads opposite to its direction in the geometry: its '
                        'polarity is reversed')
            short.setdefault(channel.node, []).append(f'{letter} reversed')
            continue
        cosines = frame @ reads
        other = int(np.argmax(np.abs(cosines)))
        if np.degrees(np.arccos(min(1.0, abs(float(cosines[other]))))) <= AGREES:
            name = f'{"XYZ"[other]}{"+" if cosines[other] > 0 else "-"}'
            said.append(f'{channel.dof} reads along {channel.node}{name} of the geometry')
            short.setdefault(channel.node, []).append(f'{letter} reads along {name}')
        else:
            said.append(f'{channel.dof} reads {angle:.0f} degrees from its direction in the '
                        'geometry')
            short.setdefault(channel.node, []).append(f'{letter} {angle:.0f} degrees off')
    return off, said, short


def _compared(recovered: Recovered, frames: Mapping[int, np.ndarray]
              ) -> tuple[list[tuple[Channel, np.ndarray]], np.ndarray, np.ndarray]:
    """The channels at the nodes of `frames` with the direction each
    reads along, those directions as rows, and the ones `frames` gives."""
    listed = [(channel, recovered.reads_along(channel)) for channel in recovered.motion.channels
              if channel.node in frames and channel.dof not in recovered.left_out]
    found = np.array([along for _channel, along in listed]).reshape(-1, 3)
    truth = np.array([channel.sign * np.asarray(frames[channel.node], dtype=float)[channel.axis]
                      for channel, _along in listed]).reshape(-1, 3)
    return listed, found, truth


def _most_agree(listed: Sequence[tuple[Channel, np.ndarray]], found: np.ndarray,
                truth: np.ndarray, hands: Sequence[bool]) -> tuple[int, np.ndarray, bool]:
    """The one turn of `found` under which the most channels read within
    `AGREES` of `truth`, fitted to those: how many do, the turn, and
    whether it is a rotation and no reflection. `hands` are the ones
    tried."""
    by_node: dict[int, list[int]] = {}
    for row, (channel, _along) in enumerate(listed):
        by_node.setdefault(channel.node, []).append(row)
    tries = [rows for rows in by_node.values() if len(rows) > 1]
    lone = [rows[0] for rows in by_node.values() if len(rows) == 1]
    tries += [[a, b] for a, b in itertools.islice(itertools.combinations(lone, 2), PAIRS)]
    best: tuple[int, float, np.ndarray, bool] | None = None
    for rows, proper in itertools.product(tries, hands):
        rotation = _turn_onto(found[rows], truth[rows], proper)
        for _ in range(3):
            near = _angles(found @ rotation.T, truth) <= AGREES
            if np.count_nonzero(near) < 2:
                break
            rotation = _turn_onto(found[near], truth[near], proper)
        angles = _angles(found @ rotation.T, truth)
        near = angles <= AGREES
        score = (int(np.count_nonzero(near)), -float(np.sum(angles[near] ** 2)))
        if best is None or score > best[:2]:
            best = (*score, rotation, proper)
    assert best is not None
    return best[0], best[2], best[3]


def turn(recovered: Recovered, *, frames: Mapping[int, np.ndarray],
         positions: Mapping[int, Sequence[float]] | None = None,
         length_unit: str | None = None) -> Recovered:
    """Sensors that were turned and not placed (`fit_directions`), set in
    the frame of a geometry that holds their nodes.

    `frames` is {node: (3, 3)}, the X, Y and Z the geometry measures each
    node in, as rows. The one turn of all the directions that the data
    leaves open is the one under which the most channels read within
    `AGREES` of their directions there, fitted to those channels. Every
    channel compared is then given how far it reads from its direction
    in the geometry (`Recovered.off`), and one further than `AGREES` is
    said: its polarity reversed, read along another axis of its node, or
    how many degrees off. A sensor of one axis keeps the geometry's other
    two axes, turned the least that brings the measured one into line.

    `positions` is {node: xyz}: a sensor whose node is in it is put
    there, and the others stay without a place.

    Raises
    ------
    ValueError
        If `recovered` was placed, or `frames` gives the directions of
        fewer than two channels that are not parallel.
    """
    if not recovered.turned_only:
        raise ValueError('the sensors were placed by six rigid motions; `place` sets those in a '
                         'known geometry')
    listed, found, truth = _compared(recovered, frames)
    if len(listed) < 2 or np.linalg.svd(truth, compute_uv=False)[1] < 1e-6:
        raise ValueError(f'the known geometry gives the direction of {len(listed)} channel'
                         f'{"s" * (len(listed) != 1)} that are not parallel; two are needed to '
                         'set the sensors in its frame')
    agreeing, rotation, _proper = _most_agree(
        listed, found, truth, (True, False) if recovered.image_open else (True,))
    angles = _angles(found @ rotation.T, truth)
    flat = np.linalg.svd(truth[angles <= AGREES], compute_uv=False)
    image_open = recovered.image_open and (len(flat) < 3 or flat[2] < 1e-6 * flat[0])
    points = {int(node): np.asarray(xyz, dtype=float) for node, xyz in (positions or {}).items()}
    off, said, short = _disagreements(listed, angles, rotation, frames)
    sensors = []
    for one in recovered.sensors:
        frame = one.frame @ rotation.T
        if one.slides and one.node in frames:
            axis = one.axes[0]
            frame = _carried(np.asarray(frames[one.node], dtype=float), axis, frame[axis])
        note = '; '.join(filter(None, [one.note, *short.get(one.node, [])]))
        sensors.append(replace(one, frame=frame, note=note,
                               position=points.get(one.node, one.position)))
    notes = list(recovered.notes)
    if 2 * agreeing < len(listed):
        notes.append(f'only {agreeing} of {len(listed)} channels read within {AGREES:g} degrees '
                     'of their directions in the geometry under any one turn of them all: the '
                     'frame is taken from those and may not be the right one')
    notes += said
    apart = [one.node for one in sensors if not one.placed]
    if points and apart:
        notes.append(f'{", ".join(str(node) for node in apart[:6])}'
                     f'{" and others" * (len(apart) > 6)}: {_NO_PLACE}')
    return replace(recovered, sensors=tuple(sensors), notes=tuple(notes), off=off,
                   agree=(agreeing, len(listed)), image_open=image_open,
                   length_unit=length_unit if points else None,
                   framed=any(one.placed for one in sensors))


def hold(recovered: Recovered, frames: Mapping[int, np.ndarray],
         positions: Mapping[int, Sequence[float]]) -> Recovered:
    """The sensors a known geometry holds given as it has them: each at
    its node, and measured in the coordinate system it measures that node
    in. The other sensors stay where the data put them.

    `positions` is {node: xyz} for the nodes the geometry holds and
    `frames` {node: (3, 3)} the X, Y and Z it measures each in, as rows,
    for the nodes that say how a sensor there is turned; a sensor at
    another keeps the axes the data gives it. Nothing is fitted here, so
    what the geometry has wrong moves no other sensor. How far the data puts each held sensor
    from its node is kept (`Recovered.from_node`), every channel of a node
    in `frames` is compared with its direction there (`Recovered.off`),
    and one that reads further than `AGREES` from it is said, as `turn`
    says it. Where the positions are a guess the directions are one too,
    and neither is compared. A sensor the data puts further than
    `WRONG_POSITION` from its node is said, and the result is then not
    relied on.

    With no sensor of three axes every axis may be reversed at once
    (`Recovered.sense_open`), and nothing in the data says so. The channels
    compared here choose: the way round is taken in which more of them read
    within `AGREES` of their directions in the geometry than read opposite.

    Raises
    ------
    ValueError
        If `recovered` was placed and is not in the known geometry's
        frame, which `place` puts it in with three of its nodes that are
        not in a line.
    """
    points = {int(node): np.asarray(xyz, dtype=float) for node, xyz in positions.items()}
    axes = {int(node): np.asarray(rows, dtype=float) for node, rows in frames.items()}
    placed = not recovered.turned_only
    if placed and not recovered.framed:
        raise ValueError('the sensors are not in the known geometry\'s frame: `place` puts them '
                         'there with three of its nodes that are not in a line')
    out = recovered
    if placed and out.relied:
        listed, found, truth = _compared(out, axes)
        angles = _angles(found, truth)
        if out.sense_open and listed:
            against = int(np.count_nonzero(angles >= 180.0 - AGREES))
            along = int(np.count_nonzero(angles <= AGREES))
            if against > along:
                out, found = _sense_reversed(out), -found
                angles = _angles(found, truth)
                listed = [(channel, -reads) for channel, reads in listed]
            out = replace(out, sense_open=against == along)
        off, said, short = _disagreements(listed, angles, np.eye(3), axes)
        sensors = [replace(one, note='; '.join(filter(None, [one.note,
                                                             *short.get(one.node, [])])))
                   for one in out.sensors]
        out = replace(out, sensors=tuple(sensors), off=off,
                      agree=(int(np.count_nonzero(angles <= AGREES)), len(listed))
                      if listed else None,
                      from_node={one.node: float(np.linalg.norm(one.position - points[one.node]))
                                 for one in out.sensors if one.node in points},
                      notes=(*out.notes, *said))
    kept = []
    for one in out.sensors:
        if one.node in points and placed:
            # a sensor at its node is not placed by the data and has no error of its own
            one = replace(one, position=points[one.node], error=None)
        if one.node in axes and one.placed:
            frame = axes[one.node]
            # a channel still reads along the direction the data gave it, which is against
            # the geometry's axis where the two point apart
            flipped = tuple(axis for axis in one.axes
                            if out.relied and one.reads_along(axis) @ frame[axis] < 0.0)
            one = replace(one, frame=frame.copy(), reversed=flipped)
        kept.append(one)
    if out.from_node:
        span = _span([one for one in out.sensors if one.placed])[0]
        far = {node: gap / span for node, gap in out.from_node.items()
               if gap > WRONG_POSITION * span}
        if far:
            out = replace(out, relied=False, notes=(
                *out.notes, 'the positions are not to be relied on: the data puts '
                + ', '.join(f'sensor {node} {share:.0%}' for node, share in far.items())
                + ' of the distance between the two farthest sensors from its position in the '
                'known geometry. A position there is wrong, or the data does not place the '
                'sensors well. Clear the coordinates of a node to have it placed from the data'))
    return replace(out, sensors=tuple(kept),
                   held=tuple(one.node for one in kept if one.node in points and one.placed))


def recover(histories: Sequence[Any], band: tuple[float, float] | None = None, *,
            records: Sequence[Sequence[int] | None] | None = None,
            averagings: Sequence[Any] | None = None, seed: int = 0) -> Recovered:
    """`rigid_motion` then `fit_poses`: the sensors of one or several
    time histories, placed and turned from their motion alone. Where six
    motions do not stand clear the sensors are placed on the six strongest
    all the same (`fit_weak`), and the result says so
    (`Recovered.unclear`)."""
    motion = rigid_motion(histories, band, records=records, averagings=averagings,
                          turned=False)
    return fit_weak(motion, seed) if motion.without_six else fit_poses(motion, seed)


def recover_orientations(histories: Sequence[Any], band: tuple[float, float] | None = None, *,
                         records: Sequence[Sequence[int] | None] | None = None,
                         averagings: Sequence[Any] | None = None) -> Recovered:
    """`rigid_motion` then `fit_directions`: how the sensors of one or
    several time histories are turned, from tests that translate the
    structure along three axes and hardly turn it. No sensor is placed.

    Raises
    ------
    NotClear
        If the three translations do not stand clear by themselves:
        because the structure turns as well, which `recover` reads, or
        because the tests do not move it along three axes.
    """
    motion = rigid_motion(histories, band, records=records, averagings=averagings)
    if motion.count == TRANSLATIONS:
        return fit_directions(motion)
    why = (motion.without_six.split('. The three translations', 1)[0].rstrip('.')
           + '. Nor do three translations stand clear of the rest: tests that move the '
           'structure along three axes are needed' if motion.without_six else
           'six rigid motions stand clear, so the tests turn the structure as well as move it. '
           'Infer Geometry reads the directions of the sensors with their positions')
    raise NotClear(why[0].upper() + why[1:], motion.bands, motion.values, motion.band,
                   MOTIONS, motion.spacing)


def assemble(recovered: Recovered) -> Any:
    """The sensors as a geometry: a node per sensor, numbered as its DOFs
    name it, placed in the global system and measured in a cartesian
    system of its own at the node, named ``Sensor <node>``, whose rows
    are the sensor's X, Y and Z. Its length unit is the recovered one,
    or none when no size was given. A sensor that was turned and not
    placed has blank coordinates (`Geometry.blank_xyz`) and is drawn at
    the origin, measured along the axes the data gives it.
    """
    from .geometry import Geometry

    sensors = recovered.sensors
    count = len(sensors)
    centers = np.array([one.position if one.placed else np.zeros(3) for one in sensors])
    cs_matrix = np.zeros((count + 1, 4, 3))
    cs_matrix[0, :3] = np.eye(3)
    cs_matrix[1:, :3] = np.array([one.frame for one in sensors])
    cs_matrix[1:, 3] = centers
    made = Geometry(
        node_id=[one.node for one in sensors], node_xyz=centers,
        node_def_cs=np.ones(count, dtype=np.int64),
        node_disp_cs=np.arange(2, count + 2),
        cs_id=np.arange(1, count + 2),
        cs_name=['', *(f'Sensor {one.node}' for one in sensors)],
        cs_type=np.zeros(count + 1, dtype=np.int64),
        cs_matrix=cs_matrix, length_unit=recovered.length_unit)
    made.blank_xyz = {one.node: 'xyz' for one in sensors if not one.placed}
    return made
