"""A plant for the simulator, built from a project's own objects.

The simulator plays a plant it is given as a file (`docs/plant-file.md`):
its rows, and either modes or an FRF matrix. This module builds the modal
kind from a shape set and the FRF kind from a set of FRFs, each at a
channel table's rows, and writes the file.

The table is the one the test will run on, read as the control service
reads it (`io.run_convert.rows_from_channel_table`). Each enabled row
with the Drive flag is a drive of the plant, in volts, at the row's node
and direction. A reference row beside them is the drive read back, which
the simulator answers itself, and is no output. Every other enabled row is
an output: an acceleration at its DOF, or the force of the drive at its
DOF, in the row's own unit. A table with no Drive row makes a modal plant
driven at its force references, each of which is then a row that reads.
The service finds a table's rows on a plant by DOF, type and unit, so
the plant's rows are written exactly as those rows are sent.

A drive is a force on the structure, and the controller outputs volts,
so each drive needs its force per volt. Nothing in a project states it.

With φ the mass-normalized shapes, m_r a mode's modal mass, ω_r its
frequency and ζ_r its damping, the acceleration at output i for a volt
at drive j is

    H_ij(s) = Σ_r  φ_ir (φ_jr k_j / m_r)  s² / (s² + s ω_r / Q_r + ω_r²)

with k_j the drive's force per volt and Q_r = 1 / (2 ζ_r). That is the
file's `acceleration` response with `output_shape` φ_ir in the output's
unit and `drive_shape` φ_jr k_j / m_r in SI, so a mode's own coordinate
in the simulator is the modal displacement in SI. A force row reads
k_j times the volts of the drive at its DOF, a constant the file holds
in `residual`. The file's `feedthrough` is written as zero.

Three changes are made to the set as it stands, and the plant says how
many modes it left out and how many it moved up:

- Every mode at or above `maximum_frequency` is left out. The simulator
  refuses the plain filter of a mode at or above half the run's sample
  rate, and so does this module when it is told the rate. With a fitted
  band such a mode is kept, and played without its resonance.
- Every mode below `rigid_frequency` is moved up to it. A rigid-body
  mode at 0 Hz has no filter the simulator can run; resting on a soft
  suspension at 1 Hz its acceleration above a few hertz is unchanged.
- A mode moved up that has no damping is given `RIGID_DAMPING`, which
  adds no peak at the suspension frequency.

A displacement or velocity row is refused: the file gives each mode one
response for every output, and that response is the acceleration's.

A plant from FRFs (`frf_plant`) plays the matrix the FRFs hold, by
convolution. Each output row needs the FRF of its quantity at its DOF
for every drive's reference, and reads it in the row's unit; a row or a
record along the other direction of an axis has its sign turned. FRFs
per unit force are scaled by the drive's force per volt, as shapes are,
and FRFs per volt of drive are played as they are. The file holds line k
at k times the line spacing from 0 Hz, so the FRFs' lines are evenly
spaced and their first line is a whole number of spacings from 0 Hz; the
lines below it are written as zero, and the simulator plays zero above
the last. Nothing is fitted and nothing is filled in: the plant is as
good as its FRFs, their noise included.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import ArrayLike

from ..units import si_factor
from .channel_table import ChannelTable
from .ranges import low_to_high
from .shapes import ShapeSet, _split_sign
from .wording import count_of

#: the damping ratio a rigid-body mode with none is given when it is
#: moved up to the rigid frequency: the highest with no peak there
RIGID_DAMPING = float(np.sqrt(0.5))

#: the samples every path of a plant with a fitted band is delayed by,
#: the file's own count when `discretization.delay` is left out
FITTED_DELAY_SAMPLES = 4

#: the quantities an output of a modal plant reads
OUTPUT_QUANTITIES = ('acceleration', 'force')

#: the rms, in volts, of the largest drive at full level in a plant scaled to a
#: specification (`scale_to`): a drive's identification runs at a tenth of its
#: ceiling at most, and a volt of one unit of force leaves a stiff structure's
#: specification tens of volts away
SCALED_DRIVE_VRMS = 1.0

#: the lines a specification given by breakpoints is read on for `scale_to`
SCALE_LINES = 1600

#: the seconds of response each new frequency of a softening mode is read from,
#: and the weight of the newest read in the running mean square it follows
SOFTENING_READ_S = 0.5
SOFTENING_SMOOTHING = 0.25

#: the share of a line's largest singular value under which a direction is left
#: out of the drives a softening mode's reference is read from. The directions
#: under a tenth take most of the drive and add little of the response, and a
#: control law holds them back: kept down to a hundredth, the RC plate's modes
#: are moved 2.7 times as far as a controlled run moves them, for 0.4 dB more
#: response
SOFTENING_TRUNCATION = 0.1

#: what the FRFs of an FRF plant are per unit of, at a drive
REFERENCE_QUANTITIES = ('force', 'voltage')

#: the samples the simulator convolves an FRF plant in at a time, which
#: is also the delay it adds, when the file names no other
FRF_BLOCK_FRAMES = 256

#: the most samples of an FRF plant's impulse response the simulator plays
FRF_MAX_TAPS = 8192

#: the most points the simulator makes an FRF plant's impulse response on
FRF_MAX_GRID = 1 << 24

#: how far a line of the FRFs may be from its place on an even grid, as
#: a share of the line spacing: the rounding of a file that kept seven
#: figures of each frequency, over a few thousand lines
LINE_TOLERANCE = 1e-3


@dataclass(frozen=True)
class PlantRow:
    """One output or drive of a plant: its DOF ('101X+'), what it reads
    ('acceleration', 'force'; empty for a drive), its unit, and the number
    of the table's channel it was made from (0 when it came from none)."""

    dof: str
    quantity: str
    unit: str
    channel: int = 0

    def as_file(self) -> dict[str, str]:
        """The row as the plant file holds it."""
        row = {'dof': self.dof, 'unit': self.unit}
        if self.quantity:
            row['quantity'] = self.quantity
        return row


class _Written:
    """A plant that is written as a plant file."""

    def as_file(self) -> dict[str, Any]:
        raise NotImplementedError

    def write(self, path: str | os.PathLike) -> str:
        """Write the plant file at `path` and return the SHA-256 of its
        bytes, which `station.select` names the file by."""
        data = json.dumps(self.as_file(), indent=1).encode('utf-8')
        from ..io.atomic import asked_first

        asked_first(path)
        Path(path).write_bytes(data)
        return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Softening:
    """How a plant's modes soften as they respond: after each read a
    mode's natural frequency is `f0 (1 - fraction r² / (1 + r²))`, with
    `r` its running rms modal displacement over its reference. At its
    reference a mode is down half of `fraction`.

    Attributes:
        modes: The softening modes, by their place in the plant, from 0.
        reference_rms: Each one's rms modal displacement at r = 1, SI.
        fraction: The largest fractional drop, which a mode approaches as
            it responds far above its reference.
        read_samples: The samples in a read, or None for the simulator's
            own count.
    """

    modes: np.ndarray
    reference_rms: np.ndarray
    fraction: float
    read_samples: int | None = None

    def as_file(self) -> dict[str, Any]:
        """The plant file's `softening`."""
        said: dict[str, Any] = {
            'modes': [int(k) for k in self.modes],
            'reference_rms': [float(v) for v in self.reference_rms],
            'fraction': float(self.fraction),
            'smoothing': SOFTENING_SMOOTHING}
        if self.read_samples is not None:
            said['read_samples'] = int(self.read_samples)
        return said


@dataclass
class ModalPlant(_Written):
    """A modal plant on a channel table's rows, as the plant file holds it.

    Attributes:
        name: The plant's name, which a run's record states.
        outputs: The output rows, in table order.
        drives: The drive rows, in table order.
        frequency: Each mode's natural frequency in Hz, after lifting.
        q: Each mode's quality factor, `1 / (2 ζ)`.
        drive_shape: `(modes, drives)`, per volt.
        output_shape: `(modes, outputs)`, in each output's unit.
        residual: `(outputs, drives)`, a force row's force per volt.
        band_hz: The top of the band the modes are fitted over, or None
            for the file's plain filter.
        transport_delay_samples: A delay common to every path.
        noise_rms: The noise added to every output, in the outputs' units.
        noise_seed: The noise's seed, or None for the simulator's own.
        lifted: How many modes were moved up to the rigid frequency.
        dropped: How many modes were at or above the maximum frequency.
        above: How many kept modes are at or above half the sample rate
            the plant was made for, `half_rate_hz`. A plant with a
            fitted band plays such a mode without its resonance, as what
            it adds below it.
        rigid_hz: The rigid frequency: a mode at or below it is a
            rigid-body mode, and never softens.
        softening: How the modes soften with level (`soften`), or None
            for a linear plant.
    """

    name: str
    outputs: list[PlantRow]
    drives: list[PlantRow]
    frequency: np.ndarray
    q: np.ndarray
    drive_shape: np.ndarray
    output_shape: np.ndarray
    residual: np.ndarray
    band_hz: float | None = None
    transport_delay_samples: int = 0
    noise_rms: float = 1e-4
    noise_seed: int | None = None
    lifted: int = 0
    dropped: int = 0
    above: int = 0
    half_rate_hz: float | None = None
    rigid_hz: float = 0.0
    softening: Softening | None = None

    #: the plant file's kind
    kind = 'modal'

    def summary(self) -> str:
        """One line on what the plant holds, for a status line."""
        said = (f'{count_of(len(self.frequency), "mode")}, {count_of(len(self.drives), "drive")}, '
                f'{count_of(len(self.outputs), "output")}')
        if self.lifted:
            said += (f'; {count_of(self.lifted, "mode")} '
                     f'moved up to {self.frequency.min():.4g} Hz')
        if self.dropped:
            said += (f'; {count_of(self.dropped, "mode")} '
                     'above the maximum frequency left out')
        if self.above:
            said += (f'; {count_of(self.above, "mode")} at or above '
                     f'{self.half_rate_hz:g} Hz, half the sample rate, kept for what '
                     f'{"they add" if self.above != 1 else "it adds"} below it')
        if self.softening is not None:
            said += f'; {self.softens()}'
        units = ', '.join(dict.fromkeys(row.unit for row in self.outputs))
        driven = getattr(self, 'driven', '')
        if self.band_hz is not None:
            said += f'; the structure\'s own response to {self.band_hz:g} Hz'
            if self.half_rate_hz is not None:
                said += f' at {2.0 * self.half_rate_hz:g} Hz'
        return (f'{said}; ' + (f'driven {driven}; ' if driven else '')
                + f'outputs in {units} per {getattr(self, "per", "volt")}')

    def softens(self) -> str:
        """What softens in the plant, in words; empty for a linear one."""
        if self.softening is None:
            return ''
        soft = self.softening
        low = self.frequency[soft.modes]
        return (f'{count_of(len(soft.modes), "mode")} from '
                f'{low_to_high(low.min(), low.max()):.4g} Hz soften'
                f'{"s" * (len(soft.modes) == 1)} with level, up to '
                f'{100.0 * soft.fraction:.3g} % lower, about half of that at the '
                "specification's full level")

    def delay_samples(self) -> int:
        """The samples every path is delayed by: the transport delay,
        and the fitted band's own delay when the plant has one."""
        fitted = FITTED_DELAY_SAMPLES if self.band_hz is not None else 0
        return int(self.transport_delay_samples) + fitted

    def frf(self, frequencies: ArrayLike,
            sample_rate: float | None = None) -> np.ndarray:
        """The plant's FRF matrix at each frequency, in Hz: `(lines,
        outputs, drives)`, each output's unit per volt.

        Without `sample_rate` this is the structure's own response: the
        sum over the modes the plant file states, with the residual,
        and no delay. A plant that softens has this response at a level
        far below its reference, before any mode has moved.

        With `sample_rate`, in Hz, it is the response the simulator
        plays at that rate. The plain filter is each mode's bilinear
        transform, exact at the mode's own frequency and bent toward
        half the sample rate away from it, so a line at f reads the
        mode's response at f_n tan(π f / fs) / tan(π f_n / fs). A plant
        with a fitted band keeps the structure's response to `band_hz`,
        behind the fit's delay; above the band the simulator holds
        nothing to this, and neither does this reading. Every path is
        turned by the delay (`delay_samples`)."""
        f = np.asarray(frequencies, dtype=float)
        ratio = f[:, None] / self.frequency[None, :]
        q = self.q[None, :]
        if sample_rate is not None and self.band_hz is None:
            turn = np.pi / float(sample_rate)
            ratio = np.tan(turn * f)[:, None] / np.tan(turn * self.frequency)[None, :]
            # the plain filter runs no mode more damped than critical
            q = np.maximum(q, 0.5)
        response = -ratio ** 2 / (1.0 - ratio ** 2 + 1j * ratio / q)
        frf = np.einsum('lr,ri,rj->lij', response, self.output_shape, self.drive_shape)
        frf = frf + self.residual[None, :, :]
        if sample_rate is not None:
            delay = np.exp(-2j * np.pi * f * self.delay_samples() / float(sample_rate))
            frf = frf * delay[:, None, None]
        return frf

    def as_file(self) -> dict[str, Any]:
        """The plant as the plant file's one JSON object."""
        said: dict[str, Any] = {
            'kind': 'modal',
            'name': self.name,
            'outputs': [row.as_file() for row in self.outputs],
            'drives': [row.as_file() for row in self.drives],
            'modes': [{'f_hz': float(f), 'q': float(q),
                       'drive_shape': [float(v) for v in drive],
                       'output_shape': [float(v) for v in output],
                       'response': 'acceleration'}
                      for f, q, drive, output in zip(self.frequency, self.q,
                                                     self.drive_shape, self.output_shape)],
            'feedthrough': 0.0,
            'transport_delay_samples': int(self.transport_delay_samples),
            'noise_rms': float(self.noise_rms),
        }
        if np.any(self.residual):
            said['residual'] = [float(v) for v in self.residual.ravel()]
        if self.band_hz is not None:
            said['discretization'] = {'kind': 'fitted', 'band_hz': float(self.band_hz)}
        if self.softening is not None:
            said['softening'] = self.softening.as_file()
        if self.noise_seed is not None:
            said['noise_seed'] = int(self.noise_seed)
        return said


@dataclass
class FrfPlant(_Written):
    """A plant that plays an FRF matrix on a channel table's rows, as the
    plant file holds it.

    Attributes:
        name: The plant's name, which a run's record states.
        outputs: The output rows, in table order.
        drives: The drive rows, in table order.
        df_hz: The line spacing in Hz. Line k is at `k * df_hz`.
        matrix: `(lines, outputs, drives)`, each output's unit per volt.
        first_line: The first line the FRFs hold; the lines below it are
            zero.
        reference: What the FRFs were per unit of: 'force' or 'voltage'.
        block_frames: The samples the simulator convolves at a time, a
            power of two, which is also the delay it adds.
        transport_delay_samples: A further delay common to every path.
        noise_rms: The noise added to every output, in the outputs' units.
        noise_seed: The noise's seed, or None for the simulator's own.
    """

    name: str
    outputs: list[PlantRow]
    drives: list[PlantRow]
    df_hz: float
    matrix: np.ndarray
    first_line: int = 0
    reference: str = 'voltage'
    block_frames: int = FRF_BLOCK_FRAMES
    transport_delay_samples: int = 0
    noise_rms: float = 1e-4
    noise_seed: int | None = None

    #: the plant file's kind
    kind = 'frf'

    @property
    def last_hz(self) -> float:
        """The frequency of the last line, above which the plant plays zero."""
        return (len(self.matrix) - 1) * self.df_hz

    def summary(self) -> str:
        """One line on what the plant holds, for a status line."""
        said = (f'{count_of(len(self.matrix), "line")} to {self.last_hz:.6g} Hz, '
                f'{len(self.drives)} '
                f'drives, {count_of(len(self.outputs), "output")}')
        if self.first_line:
            said += f'; no response below {self.first_line * self.df_hz:.6g} Hz'
        units = ', '.join(dict.fromkeys(row.unit for row in self.outputs))
        return f'{said}; outputs in {units} per volt'

    def played_samples(self, sample_rate: float) -> tuple[int, int]:
        """(the samples one period of the FRFs' lines takes at `sample_rate`
        on the simulator's grid, the samples of it the simulator plays).
        When the second is the smaller, the impulse response is cut short
        and its tail tapered, and peaks narrower than the kept length can
        resolve are played wider and lower than the FRFs hold them."""
        points = max(2, int(np.ceil(float(sample_rate) / self.df_hz - 1e-9)))
        if points > FRF_MAX_GRID:
            raise ValueError(
                f'lines {self.df_hz:g} Hz apart played at {sample_rate:g} Hz need more '
                f'than {FRF_MAX_GRID} points of impulse response; the simulator makes '
                'no more')
        grid = 1 << (points - 1).bit_length()
        return grid, min(grid, FRF_MAX_TAPS)

    def delay_samples(self, sample_rate: float | None = None) -> int:
        """The samples every path is delayed by: the transport delay and
        the block the simulator convolves in, which is never longer than
        the impulse response it plays at `sample_rate`."""
        block = int(self.block_frames)
        if sample_rate is not None:
            block = min(block, self.played_samples(sample_rate)[1])
        return int(self.transport_delay_samples) + block

    def _impulse(self, sample_rate: float) -> np.ndarray:
        """The impulse responses the simulator plays at `sample_rate`,
        `(outputs, drives, samples)`, made as it makes them: the matrix
        interpolated line to line onto a grid of a power of two points,
        zero above the last line, the lines at 0 Hz and at half the rate
        real; the inverse transform; and, when that is longer than the
        simulator plays, the kept length with its last quarter tapered by
        a half cosine."""
        rate = float(sample_rate)
        grid, taps = self.played_samples(rate)
        lines = len(self.matrix)
        f = np.arange(grid // 2 + 1) * (rate / grid)
        x = f / self.df_hz
        below = np.minimum(np.floor(x).astype(int), lines - 1)
        above = np.minimum(below + 1, lines - 1)
        share = x - below
        beyond = f > self.last_hz + 1e-9 * self.df_hz
        window = np.ones(taps)
        if taps < grid:
            start = taps - taps // 4
            window[start:] = 0.5 * (1.0 + np.cos(
                np.pi * (np.arange(start, taps) - start) / (taps - start)))
        impulse = np.empty((len(self.outputs), len(self.drives), taps))
        for i in range(len(self.outputs)):
            for j in range(len(self.drives)):
                element = self.matrix[:, i, j]
                spectrum = element[below] + (element[above] - element[below]) * share
                spectrum[beyond] = 0.0
                # the inverse transform reads the lines at 0 Hz and at half the rate
                # as real, which is what the simulator makes them
                impulse[i, j] = np.fft.irfft(spectrum, n=grid)[:taps] * window
        return impulse

    def frf(self, frequencies: ArrayLike,
            sample_rate: float | None = None) -> np.ndarray:
        """The plant's FRF matrix, each output's unit per volt of drive.

        Parameters
        ----------
        frequencies : array_like
            Frequencies in Hz.
        sample_rate : float, optional
            The sample rate of the run, in Hz. When given, the result is
            the response the simulator plays at that rate, with its
            delay: the response of the impulse responses it makes from
            the matrix. It is the matrix at the FRFs' own lines when
            those lines' period is a power of two samples and no longer
            than the simulator plays (`played_samples`). When omitted,
            the result is the matrix itself, read line to line, with no
            delay.

        Returns
        -------
        numpy.ndarray
            Complex, `(len(frequencies), outputs, drives)`.
        """
        f = np.asarray(frequencies, dtype=float)
        if sample_rate is None:
            x = np.arange(len(self.matrix)) * self.df_hz
            out = np.empty((len(f), len(self.outputs), len(self.drives)), dtype=complex)
            for i in range(len(self.outputs)):
                for j in range(len(self.drives)):
                    element = self.matrix[:, i, j]
                    out[:, i, j] = (np.interp(f, x, element.real, right=0.0)
                                    + 1j * np.interp(f, x, element.imag, right=0.0))
            return out
        rate = float(sample_rate)
        impulse = self._impulse(rate)
        taps = impulse.shape[-1]
        flat = impulse.reshape(-1, taps).T
        out = np.empty((len(f), flat.shape[1]), dtype=complex)
        sample = np.arange(taps)
        # a few lines at a time: the kernel is lines by samples
        for at in range(0, len(f), 64):
            turn = -2j * np.pi * f[at:at + 64, None] / rate
            out[at:at + 64] = np.exp(turn * sample[None, :]) @ flat
        delay = np.exp(-2j * np.pi * f * self.delay_samples(rate) / rate)
        return out.reshape(len(f), *impulse.shape[:2]) * delay[:, None, None]

    def as_file(self) -> dict[str, Any]:
        """The plant as the plant file's one JSON object."""
        said: dict[str, Any] = {
            'kind': 'frf',
            'name': self.name,
            'outputs': [row.as_file() for row in self.outputs],
            'drives': [row.as_file() for row in self.drives],
            'frf': {'df_hz': float(self.df_hz),
                    're': [float(v) for v in self.matrix.real.ravel()],
                    'im': [float(v) for v in self.matrix.imag.ravel()],
                    'block_frames': int(self.block_frames)},
            'transport_delay_samples': int(self.transport_delay_samples),
            'noise_rms': float(self.noise_rms),
        }
        if self.noise_seed is not None:
            said['noise_seed'] = int(self.noise_seed)
        return said


def _drives_from_references(rows: list[dict[str, Any]]
                            ) -> tuple[list[dict[str, Any]], dict[int, float]]:
    """`rows` with a Drive row added for each enabled reference row, at its node and
    direction, and the reference made a row that reads; and the force in newtons a
    unit of each added drive is, by the drive row's number."""
    references = [row for row in rows if row['enabled'] and row['role'] == 'reference']
    if not references:
        raise ValueError('the table has no enabled Drive row and no reference row, so '
                         'the structure has nothing to drive it; mark where the structure is '
                         'driven as a reference')
    out = [dict(row, role='monitor') if row in references else row for row in rows]
    number = max(row['index'] for row in rows)
    force: dict[int, float] = {}
    for row in references:
        quantity = str(row.get('channel_type', '')).strip()
        if quantity != 'force':
            raise ValueError(
                f'channel {row["index"]} is a reference of {quantity or "no type"}; a shape '
                'set gives the response to a force, so its drive is a force reference')
        number += 1
        force[number] = si_factor(row['units'], 'force')
        out.append(dict(row, index=number, role='drive', units='V', channel_type='voltage',
                        sensitivity_mv_per_eu=1000.0, range_max=10.0, control_group=None,
                        description=f'simulated drive: one unit is 1 {row["units"]} at '
                                    f'{row.get("node")}{row.get("direction")}',
                        abort={key: None for key in row.get('abort', {})}))
        out[-1].pop('analysis_role', None)
    return out, force


def _drives_asked(plant: ModalPlant, specification: Any, sample_rate: float | None,
                  tolerance: float | None = None) -> tuple[np.ndarray, float, np.ndarray] | None:
    """(the lines `specification` is written at, their spacing, the drives'
    spectral density matrix at each, V²/Hz) that would make it at the plant's
    rows through the plant as it stands, at full level and open loop:
    `conj(Z) S Z^T`, with `Z` the truncated inverse `predict_drives` makes, at its
    own tolerance when none is given. A pair of channels the specification does not hold moves
    independently here. The plant's FRFs are the ones played at `sample_rate`
    when it is given.

    None when the specification asks nothing the plant can be scaled by: a
    channel that is not an acceleration row of the plant, or no line below half
    the sample rate where every channel is written."""
    from .compliance import record_on_lines
    from .drive_prediction import TRUNCATION, regularized_inverse, through
    from .matrix_checks import matrix_entries

    entries = matrix_entries(specification)
    channels = list(dict.fromkeys(row for _i, row, column in entries if row == column))
    outputs = {(_split_sign(row.dof)[0], row.quantity): k
               for k, row in enumerate(plant.outputs)}
    at, signs = [], []
    for dof, quantity in channels:
        base, sign = _split_sign(str(dof))
        if (base, quantity) not in outputs:
            return None
        at.append(outputs[(base, quantity)])
        signs.append(sign * _split_sign(plant.outputs[at[-1]].dof)[1])
    if not at:
        return None
    lines = np.asarray(specification.abscissa, dtype=float)
    steps = np.diff(lines)
    if len(lines) < 3 or not np.allclose(steps, steps[0], rtol=1e-6):
        # breakpoints: read on even lines over the span they cover
        lines = np.linspace(lines.min(), lines.max(), SCALE_LINES)
    lines = lines[lines > 0.0]
    if sample_rate is not None:
        lines = lines[lines < 0.5 * float(sample_rate)]
    if len(lines) < 2:
        return None
    index = {key: k for k, key in enumerate(channels)}
    target = np.zeros((len(lines), len(at), len(at)), dtype=np.complex128)
    held = set()
    for i, row, column in entries:
        if row in index and column in index:
            target[:, index[row], index[column]] = record_on_lines(specification, i, lines)
            held.add((index[row], index[column]))
    for a, b in held:
        if (b, a) not in held:
            target[:, b, a] = np.conj(target[:, a, b])
    autos = np.real(np.einsum('lii->li', target))
    written = (np.isfinite(target).all(axis=(1, 2)) & (autos > 0.0).all(axis=1))
    if not written.any():
        return None
    # the specification is SI; each plant row is in its own unit
    unit = np.array([si_factor(plant.outputs[k].unit, plant.outputs[k].quantity) for k in at])
    through_plant = (plant.frf(lines[written], sample_rate)[:, at, :]
                     * (unit * np.array(signs))[None, :, None])
    inverse, _kept = regularized_inverse(
        through_plant, tolerance=TRUNCATION if tolerance is None else tolerance)
    return lines[written], float(lines[1] - lines[0]), through(inverse, target[written])


def drive_volts(plant: ModalPlant, specification: Any,
                sample_rate: float | None = None) -> np.ndarray | None:
    """The rms of each drive, in volts, that `specification` asks for at full
    level (`_drives_asked`), or None when it asks nothing the plant can be
    scaled by."""
    asked = _drives_asked(plant, specification, sample_rate)
    if asked is None:
        return None
    _lines, spacing, drives = asked
    density = np.real(np.einsum('lii->li', drives))
    volts = np.sqrt(np.maximum(density, 0.0).sum(axis=0) * spacing)
    return volts if np.all(np.isfinite(volts)) and volts.max() > 0.0 else None


def soften(plant: ModalPlant, specification: Any, fraction: float, *,
           above_hz: float | None = None, sample_rate: float | None = None) -> None:
    """Make the plant's modes soften as they respond (`Softening`), each by
    `fraction` at most.

    A mode's reference is its rms modal displacement at `specification`'s full
    level: the drives the specification asks for of the plant before it
    softens, with the directions it hardly responds in left out
    (`SOFTENING_TRUNCATION`), through the mode's drive shape and
    `1 / (s² + s ω / Q + ω²)`. So a softening mode is about half of `fraction`
    down at full level, more or less as the law drives it, and within a
    hundredth of `fraction` of its own frequency 20 dB below it.

    A rigid-body mode has no stiffness to lose: no mode at or below the
    plant's rigid frequency softens, nor one at or below `above_hz`, which is
    for a structure on soft supports, whose rigid-body modes are above it. A
    mode at or above half the sample rate is played without its resonance and
    does not soften either, and nor does one the drives do not reach."""
    if not (np.isfinite(fraction) and 0.0 < fraction < 1.0):
        raise ValueError('the softening is the largest drop of a mode\'s frequency as a '
                         'fraction of it, above 0 and below 1')
    if plant.band_hz is None:
        raise ValueError('a structure that softens is played from modes fitted over a band; '
                         'give the band')
    asked = _drives_asked(plant, specification, sample_rate, SOFTENING_TRUNCATION)
    if asked is None:
        raise ValueError('the softening is set by how far each mode moves at the '
                         "specification's full level, and the specification asks nothing of "
                         "this structure: its channels are not all accelerations the structure reads, "
                         'or it has no line below half the sample rate')
    lines, spacing, drives = asked
    floor = max(plant.rigid_hz, 0.0 if above_hz is None else float(above_hz))
    elastic = plant.frequency > floor
    if plant.half_rate_hz is not None:
        elastic &= plant.frequency < plant.half_rate_hz
    s, w = 2j * np.pi * lines[:, None], 2.0 * np.pi * plant.frequency[None, :]
    moved = plant.drive_shape[None, :, :] / (s ** 2 + s * w / plant.q + w ** 2)[:, :, None]
    density = np.real(np.einsum('lri,lij,lrj->lr', np.conj(moved), drives, moved))
    rms = np.sqrt(np.maximum(density, 0.0).sum(axis=0) * spacing)
    modes = np.flatnonzero(elastic & (rms > 0.0))
    if not len(modes):
        raise ValueError(f'no mode of the structure can soften: none above {floor:g} Hz is '
                         'reached by the drives')
    rate = None if plant.half_rate_hz is None else 2.0 * plant.half_rate_hz
    plant.softening = Softening(
        modes=modes, reference_rms=rms[modes], fraction=float(fraction),
        read_samples=None if rate is None else max(1, round(SOFTENING_READ_S * rate)))


def scale_to(plant: ModalPlant, specification: Any,
             sample_rate: float | None = None) -> float | None:
    """Scale the plant's drives so that the largest drive `specification` asks
    for is `SCALED_DRIVE_VRMS` at full level, and say so in its summary and on
    its drive rows. Nothing in a project states the gain of an amplifier and a
    shaker, and a simulation has neither: this is the gain a test would be set
    up with, so that the drives sit inside a setup's ceilings. The force rows
    still read the force in their own unit.

    Returns the factor each drive was scaled by, or None, with the plant left
    as it was, when `drive_volts` has nothing to scale by."""
    volts = drive_volts(plant, specification, sample_rate)
    if volts is None:
        return None
    gain = float(volts.max()) / SCALED_DRIVE_VRMS
    plant.drive_shape = plant.drive_shape * gain
    plant.residual = plant.residual * gain
    force = getattr(plant, 'force_units', 'N')
    plant.per = (f'volt of drive, each {gain:.4g} {force}, which puts the largest drive '
                 f'the specification asks for at {SCALED_DRIVE_VRMS:g} V rms')
    plant.rows = [dict(row, description=str(row.get('description') or '').replace(
                      'one unit is 1 ', f'one volt is {gain:.4g} '))
                  if row.get('role') == 'drive' else row for row in plant.rows]
    return gain


def _controls_at(rows: list[dict[str, Any]], controls: Sequence[str]) -> list[dict[str, Any]]:
    """`rows` with the control role on the acceleration rows at the DOFs `controls`
    names, and on no other row."""
    wanted = {_split_sign(str(dof))[0] for dof in controls}
    out, found = [], set()
    for row in rows:
        if row['role'] in ('control', 'monitor'):
            base = _split_sign(f'{row.get("node")}{str(row.get("direction", "")).strip()}')[0]
            at = (row['enabled'] and base in wanted
                  and str(row.get('channel_type', '')).strip() == 'acceleration')
            if at:
                found.add(base)
            row = dict(row, role='control' if at else 'monitor')
        out.append(row)
    missing = sorted(wanted - found)
    if missing:
        raise ValueError(f'the table has no enabled acceleration row at {", ".join(missing)}, '
                         'where the specification asks for control')
    return out


def _per_drive(force_per_volt: float | Sequence[float], drives: int) -> np.ndarray:
    values = np.atleast_1d(np.asarray(force_per_volt, dtype=float))
    if values.ndim != 1 or len(values) not in (1, drives):
        raise ValueError(f'force per volt is one value or one for each of the '
                         f'{count_of(drives, "drive")}, in table order; {values.size} were given')
    if not np.all(np.isfinite(values)) or np.any(values <= 0.0):
        raise ValueError('force per volt is a positive number for every drive')
    return np.broadcast_to(values, (drives,)).astype(float)


def _settings(transport_delay_samples: int, noise_rms: float) -> None:
    """Refuse a delay or a noise level no plant can have."""
    if int(transport_delay_samples) != transport_delay_samples or transport_delay_samples < 0:
        raise ValueError('the transport delay is a whole number of samples, 0 or more')
    if not np.isfinite(noise_rms) or noise_rms < 0.0:
        raise ValueError('the noise is a standard deviation, 0 or more')


def _rows(table: ChannelTable) -> tuple[list[PlantRow], list[PlantRow]]:
    """(drives, outputs) of `table`, each in table order, read as the
    control service is sent it: the enabled Drive rows, in volts, and
    every other enabled row but a reference, of any type its unit is a
    unit of."""
    from ..io.run_convert import rows_from_channel_table

    if not table.has_controller_settings:
        # as the service sends such a table to a test: every row on, none a drive
        table = copy.deepcopy(table)
        table.add_controller_settings()
    sent = [row for row in rows_from_channel_table(table) if row['enabled']]
    if not any(row['role'] == 'drive' for row in sent):
        raise ValueError('the table has no enabled Drive row, so the structure has '
                         'nothing to drive it; mark each shaker output as a drive')
    drives: list[PlantRow] = []
    outputs: list[PlantRow] = []
    for row in sent:
        number = row['index']
        node, direction = row.get('node'), str(row.get('direction', '')).strip()
        if node is None or not direction:
            raise ValueError(f'channel {number} has no node or direction, and a '
                             "structure's rows are found by them")
        dof = f'{node}{direction}'
        if row['role'] == 'reference':
            # the drive read back, as in `modal_plant`: the simulator answers it itself
            continue
        if row['role'] == 'drive':
            if row['units'] != 'V':
                raise ValueError(f'channel {number} is a drive in {row["units"]}; '
                                 'a drive here is in V')
            if any(_split_sign(d.dof)[0] == _split_sign(dof)[0] for d in drives):
                raise ValueError(f'channel {number} is a second drive at '
                                 f'{_split_sign(dof)[0]}; a structure has one drive at a DOF')
            drives.append(PlantRow(dof, '', 'V', number))
            continue
        quantity = str(row.get('channel_type', '')).strip()
        if not quantity:
            raise ValueError(
                f'channel {number} has no type, so the structure cannot tell what it reads; '
                'set its type')
        if any(o.dof == dof and o.quantity == quantity for o in outputs):
            raise ValueError(f'channel {number} is a second {quantity} at {dof}')
        # refuses a unit that is not of the row's type, by name
        si_factor(row['units'], quantity)
        outputs.append(PlantRow(dof, quantity, row['units'], number))
    if not outputs:
        raise ValueError('the table has no enabled row but its drives, so the '
                         'structure has nothing to read')
    return drives, outputs


def modal_plant(shapes: ShapeSet, table: ChannelTable, *,
                force_per_volt: float | Sequence[float] | None = None,
                force_unit: str = 'N',
                controls: Sequence[str] | None = None,
                name: str = 'Structure',
                maximum_frequency: float | None = None,
                rigid_frequency: float = 1.0,
                sample_rate: float | None = None,
                band_hz: float | None = None,
                transport_delay_samples: int = 0,
                noise_rms: float = 1e-4,
                noise_seed: int | None = None) -> ModalPlant:
    """The modal plant of `shapes` on the rows of `table`.

    Parameters
    ----------
    shapes : ShapeSet
        Real, mass-normalized shapes with a declared mass unit, covering
        the DOF of every enabled row.
    table : ChannelTable
        The test's channel table. Its enabled Drive rows are the
        plant's drives and its other enabled rows but its references
        the outputs, each in table order. A table with no enabled Drive
        row, as one without the controller's columns, is driven at its
        enabled force references instead, a unit of each drive being a
        unit of that force; a table with neither is refused.
    force_per_volt : float or sequence of float, optional
        The force a volt of drive puts on the structure, in
        `force_unit`: one value for every drive, or one for each in
        table order. A volt is one unit of force when omitted, in the
        unit of the table's first force row, or in `force_unit` when it
        has none. Not read when the drives are force references.
    force_unit : str, default 'N'
        The unit `force_per_volt` is in.
    controls : sequence of str, optional
        The DOFs control goes on: the acceleration rows there are given
        the control role and every other output is a monitor. The
        table's own roles are kept when omitted.
    name : str, default 'Structure'
        The plant's name, which a run's record states.
    maximum_frequency : float, optional
        Modes at or above this frequency, in Hz, are left out. Every
        mode is kept when omitted.
    rigid_frequency : float, default 1.0
        Modes below this frequency, in Hz, are moved up to it.
    sample_rate : float, optional
        The sample rate the plant will be played at, in Hz. When given,
        a fitted band that reaches half of it is refused here, as the
        simulator would refuse it at the start of the run, and so is a
        kept mode at or above half of it unless `band_hz` is given.
    band_hz : float, optional
        The top of the band, in Hz, that each mode's filter is fitted
        over, below half the run's sample rate. When omitted the plant
        uses the file's plain filter, which reads low near half the
        sample rate. A mode at or above half the sample rate is kept
        for what it adds below it, and played without its resonance.
    transport_delay_samples : int, default 0
        A delay common to every path, in samples.
    noise_rms : float, default 1e-4
        The standard deviation of the white noise added to every
        output, in the outputs' units.
    noise_seed : int, optional
        The noise's seed. The simulator's own when omitted.

    Returns
    -------
    ModalPlant
        The plant, with its rows and how many modes were lifted and
        left out.

    Raises
    ------
    ValueError
        If the set is complex, has no mass unit or no drive-point scale,
        or holds a value that is not finite; if the table has neither
        an enabled Drive row nor an enabled reference, a reference it
        would be driven at is not a force, or it has no enabled output;
        if a row has no node or direction, a Drive row is not in volts,
        two drives or two outputs of one type share a DOF, an output is
        not an acceleration or a force, or a force row has no drive at
        its DOF; if `controls` names a DOF with no enabled acceleration
        row; if the set has no coefficient at a row's DOF; if a
        kept mode above the rigid frequency has no damping; if the
        maximum frequency leaves out every mode; if the fitted band, or
        with no band a kept mode, is at or above half the sample rate
        given; or if a setting is out of range.
    """
    if shapes.is_complex or np.iscomplexobj(shapes.modal_mass):
        raise ValueError('the shape set is complex; a structure here is built '
                         'from real modes')
    if not shapes.units_defined:
        raise ValueError('the shape set has no mass unit, so the structure '
                         'would have no physical scale; declare it first')
    if shapes.unscaled:
        raise ValueError('the shape set was fitted with no drive point, so '
                         'its modal masses are a convention, not a scale')
    _settings(transport_delay_samples, noise_rms)
    if band_hz is not None and not (np.isfinite(band_hz) and band_hz > 0.0):
        raise ValueError('the fitted band is a frequency above 0 Hz')
    if not (np.isfinite(rigid_frequency) and rigid_frequency > 0.0):
        raise ValueError('the rigid frequency is above 0 Hz: the simulator '
                         'cannot run a mode at 0 Hz')

    nyquist = None
    if sample_rate is not None:
        if not (np.isfinite(sample_rate) and sample_rate > 0.0):
            raise ValueError('the sample rate is above 0 Hz')
        nyquist = 0.5 * float(sample_rate)
        if band_hz is not None and band_hz >= nyquist:
            raise ValueError(f'the fitted band, to {band_hz:g} Hz, reaches the Nyquist '
                             f'frequency, {nyquist:g} Hz, of a run at {sample_rate:g} Hz')

    if not table.has_controller_settings:
        # as the service sends such a table to a test: every row on, none a drive
        table = copy.deepcopy(table)
        table.add_controller_settings()
    from ..io.run_convert import rows_from_channel_table

    rows = rows_from_channel_table(table)
    own_force: dict[int, float] = {}
    if not any(row['role'] == 'drive' and row['enabled'] for row in rows):
        # the table marks no output channel, so nothing in it says where the structure
        # is driven but its force references: a force gauge sits where the force goes
        # in. Each gets a drive, a unit of which is a unit of that force, and the
        # reference itself becomes a row that reads it. A table with Drive rows is
        # driven at them, and its references are measurements only.
        rows, own_force = _drives_from_references(rows)
    if controls is not None:
        rows = _controls_at(rows, controls)
    sent = [row for row in rows if row['enabled']]
    drives: list[PlantRow] = []
    outputs: list[PlantRow] = []
    for row in sent:
        number = row['index']
        node, direction = row.get('node'), str(row.get('direction', '')).strip()
        if node is None or not direction:
            raise ValueError(f'channel {number} has no node or direction, and a '
                             "structure's rows are found by them")
        dof = f'{node}{direction}'
        if row['role'] == 'reference':
            # with Drive rows in the table a reference is the drive read back, which the
            # simulator answers itself: it is no output of the plant
            continue
        if row['role'] == 'drive':
            if row['units'] != 'V':
                raise ValueError(f'channel {number} is a drive in {row["units"]}; '
                                 'a drive here is in V')
            if any(_split_sign(d.dof)[0] == _split_sign(dof)[0] for d in drives):
                raise ValueError(f'channel {number} is a second drive at '
                                 f'{_split_sign(dof)[0]}; a structure has one drive at a DOF')
            drives.append(PlantRow(dof, '', 'V', number))
            continue
        quantity = str(row.get('channel_type', '')).strip()
        if not quantity:
            raise ValueError(f'channel {number} has no type, so the structure cannot tell '
                             'what it reads; set its type to acceleration or force')
        if quantity not in OUTPUT_QUANTITIES:
            raise ValueError(
                f'channel {number} is a {quantity}; a structure from modes reads '
                "accelerations and its drives' forces")
        if any(o.dof == dof and o.quantity == quantity for o in outputs):
            raise ValueError(f'channel {number} is a second {quantity} at {dof}')
        # refuses a unit that is not of the row's type, by name
        si_factor(row['units'], quantity)
        outputs.append(PlantRow(dof, quantity, row['units'], number))
    if not outputs:
        raise ValueError('the table has no enabled row but its drives, so the '
                         'structure has nothing to read')
    if own_force:
        per_volt = np.array([own_force[row.channel] for row in drives])
    elif force_per_volt is None:
        # nothing states the amplifier and shaker's gain, and a simulation needs none:
        # a volt of drive is one unit of force, in the unit the table's force rows read
        unit = next((row['units'] for row in rows
                     if row['enabled'] and str(row.get('channel_type', '')).strip() == 'force'),
                    force_unit)
        per_volt = np.full(len(drives), si_factor(unit, 'force'))
        volt_is = f'volt of drive, each 1 {unit}'
        force_name = unit
    else:
        per_volt = _per_drive(force_per_volt, len(drives)) * si_factor(force_unit, 'force')

    keep = np.ones(shapes.num_shapes, dtype=bool)
    if maximum_frequency is not None:
        keep = shapes.frequency < float(maximum_frequency)
        if not keep.any():
            raise ValueError(
                f'a maximum of {maximum_frequency:g} Hz drops every mode; '
                f'the lowest is at {shapes.frequency.min():.4g} Hz')
    frequency = shapes.frequency[keep].astype(float)
    # a mode at or above half the sample rate still adds to the response below it. A
    # plant with a fitted band keeps it, played without its resonance; the plain
    # filter has no way to play one
    over = np.zeros(len(frequency), dtype=bool) if nyquist is None else frequency >= nyquist
    if over.any() and band_hz is None:
        raise ValueError(
            f'{int(over.sum())} mode{"s" * int(over.sum() != 1)} of the set, the lowest '
            f'at {frequency[over].min():.6g} Hz, are at or above the Nyquist frequency, '
            f'{nyquist:g} Hz, of a run at {sample_rate:g} Hz; fit the modes over a band '
            'to keep what they add below it, or set the maximum frequency below it to '
            'leave them out')
    zeta = shapes.damping[keep].astype(float)
    mass = shapes.modal_mass[keep].astype(np.float64)
    rigid = frequency < float(rigid_frequency)
    undamped = ~rigid & ~(zeta > 0.0)
    if undamped.any():
        first = int(np.flatnonzero(undamped)[0])
        raise ValueError(
            f'{int(undamped.sum())} mode{"s" * int(undamped.sum() != 1)} of the set '
            f'have no damping, the first at {frequency[first]:.4g} Hz; a mode '
            'with none rings without end, so give the modes their damping first')
    zeta = np.where(rigid & ~(zeta > 0.0), RIGID_DAMPING, zeta)
    frequency = np.maximum(frequency, float(rigid_frequency))
    lookup = shapes._dof_lookup()

    def phi(dof: str) -> np.ndarray:
        base, sign = _split_sign(dof)
        if base not in lookup:
            raise ValueError(f'the shape set has no coefficient at {base}, '
                             'a DOF the table names')
        column, stored = lookup[base]
        return shapes.shape_matrix[keep, column].real * (sign * stored)

    # the stored shapes are SI: a drive shape is the modal force of a
    # volt over the modal mass, and each output is put in its own unit
    drive_shape = np.column_stack([phi(row.dof) / mass * per_volt[j]
                                   for j, row in enumerate(drives)])
    output_shape = np.zeros((len(frequency), len(outputs)))
    residual = np.zeros((len(outputs), len(drives)))
    for i, row in enumerate(outputs):
        unit = si_factor(row.unit, row.quantity)
        if row.quantity == 'acceleration':
            output_shape[:, i] = phi(row.dof) / unit
            continue
        base, sign = _split_sign(row.dof)
        at = [j for j, drive in enumerate(drives) if _split_sign(drive.dof)[0] == base]
        if not at:
            raise ValueError(f'the force row at {row.dof} has no drive at its DOF; '
                             "a structure from modes reads its drives' forces only")
        residual[i, at[0]] = sign * _split_sign(drives[at[0]].dof)[1] * per_volt[at[0]] / unit
    if not (np.all(np.isfinite(drive_shape)) and np.all(np.isfinite(output_shape))
            and np.all(np.isfinite(frequency)) and np.all(np.isfinite(zeta))):
        raise ValueError('the shape set holds a value that is not finite at the '
                         "table's DOFs, so the structure cannot be played")
    made = ModalPlant(name=name, outputs=outputs, drives=drives, frequency=frequency,
                      q=1.0 / (2.0 * zeta), drive_shape=drive_shape,
                      output_shape=output_shape, residual=residual,
                      band_hz=None if band_hz is None else float(band_hz),
                      transport_delay_samples=int(transport_delay_samples),
                      noise_rms=float(noise_rms), noise_seed=noise_seed,
                      lifted=int(np.count_nonzero(rigid)),
                      dropped=int(np.count_nonzero(~keep)),
                      above=int(np.count_nonzero(over)), half_rate_hz=nyquist,
                      rigid_hz=float(rigid_frequency))
    # the table as the control service takes it for this plant: its rows in order, a
    # drive made from a reference among them
    # a test writes its reference by a control's name, and the rows of a tri-axial sensor
    # often share one: rows that share a name are named by their DOF as well
    names = [row.get('description') or '' for row in rows if row['enabled']]
    rows = [dict(row, description=f'{row.get("node")}{str(row.get("direction", "")).strip()} '
                                  f'{row.get("description") or ""}'.strip())
            if row['enabled'] and names.count(row.get('description') or '') > 1 else row
            for row in rows]
    made.rows = rows
    made.driven = ('at its Drive rows' if not own_force else
                   'at its force references, since the table has no Drive row')
    if not own_force and force_per_volt is None:
        made.per = volt_is
        made.force_units = force_name
    elif not own_force:
        made.force_units = force_unit
    if own_force:
        by_number = {row['index']: row for row in rows}
        made.force_units = ' and '.join(dict.fromkeys(
            next(r['units'] for r in rows
                 if r['role'] == 'monitor' and r.get('channel_type') == 'force'
                 and (r.get('node'), r.get('direction')) == (by_number[d.channel].get('node'),
                                                             by_number[d.channel].get('direction')))
            for d in drives))
        made.per = made.force_units + ' of drive'
    return made


def _even_lines(lines: np.ndarray) -> tuple[float, int]:
    """(the line spacing, the number of the first line counted from 0 Hz)
    of FRFs whose lines are evenly spaced on a grid from 0 Hz; refused
    otherwise, with the place named."""
    if len(lines) < 2:
        raise ValueError('the FRFs have one line; a structure plays two or more, '
                         'evenly spaced')
    if not np.all(np.isfinite(lines)) or lines[0] < 0.0:
        raise ValueError("the FRFs' frequencies are not all finite and 0 Hz or more")
    spacing = float(lines[-1] - lines[0]) / (len(lines) - 1)
    steps = np.diff(lines)
    off = np.abs(lines - (lines[0] + spacing * np.arange(len(lines))))
    if not spacing > 0.0 or off.max() > LINE_TOLERANCE * spacing:
        at = int(np.argmax(np.abs(steps - spacing)))
        raise ValueError(
            f"the FRFs' lines are not evenly spaced: {steps[at]:.6g} Hz from "
            f'{lines[at]:.6g} Hz to the next line, and {spacing:.6g} Hz on average; '
            'a structure plays evenly spaced lines')
    first = float(lines[0]) / spacing
    if abs(first - round(first)) > LINE_TOLERANCE:
        raise ValueError(
            f"the FRFs' first line, {lines[0]:.6g} Hz, is not a whole number of their "
            f'{spacing:.6g} Hz spacing from 0 Hz, where a structure\'s lines are counted from')
    return spacing, round(first)


def frf_plant(frf: Any, table: ChannelTable, *,
              force_per_volt: float | Sequence[float] | None = None,
              force_unit: str = 'N',
              name: str = 'Structure',
              records: Sequence[int] | None = None,
              sample_rate: float | None = None,
              block_frames: int = FRF_BLOCK_FRAMES,
              transport_delay_samples: int = 0,
              noise_rms: float = 1e-4,
              noise_seed: int | None = None) -> FrfPlant:
    """The plant that plays `frf` on the rows of `table`.

    Parameters
    ----------
    frf : Frf
        FRFs with declared units, on evenly spaced lines, holding each
        output row's quantity at its DOF for the reference at every
        drive's DOF. The references are forces or drive voltages, all
        one or the other.
    table : ChannelTable
        The test's channel table. Its enabled Drive rows are the
        plant's drives and its other enabled rows but its references
        the outputs, each in table order.
    force_per_volt : float or sequence of float, optional
        The force a volt of drive puts on the structure, in
        `force_unit`: one value for every drive, or one for each in
        table order. FRFs per unit force need it; FRFs per volt of
        drive are played as they are, and it is refused for them.
    force_unit : str, default 'N'
        The unit `force_per_volt` is in.
    name : str, default 'Structure'
        The plant's name, which a run's record states.
    records : sequence of int, optional
        The records the plant is read from; all of them when omitted.
    sample_rate : float, optional
        The sample rate the plant will be played at, in Hz. When given,
        lines too fine for the simulator to play at that rate are
        refused here, as it would refuse them at the start of the run.
    block_frames : int, default 256
        The samples the simulator convolves at a time, a power of two.
        Every path is delayed by as many.
    transport_delay_samples : int, default 0
        A further delay common to every path, in samples.
    noise_rms : float, default 1e-4
        The standard deviation of the white noise added to every
        output, in the outputs' units.
    noise_seed : int, optional
        The noise's seed. The simulator's own when omitted.

    Returns
    -------
    FrfPlant
        The plant, with its rows.

    Raises
    ------
    ValueError
        If no record is picked or a picked record has no declared
        units; if the lines are not evenly spaced on a grid from 0 Hz;
        if the table has no enabled Drive row or no enabled output, or
        a row cannot be placed (`modal_plant` lists the cases); if the
        FRFs have no reference at a drive's DOF, more than one, or one
        that is not a force or a voltage, or forces at some drives and
        voltages at others; if the FRFs are per unit force and no force
        per volt is given, or per volt and one is; if the FRFs do not
        hold an output row's quantity at its DOF for a drive, or hold
        it twice; if a value read is not finite, or every one is zero;
        or if a setting is out of range.
    """
    from .data import UNKNOWN, channel_quantities

    _settings(transport_delay_samples, noise_rms)
    if int(block_frames) != block_frames or block_frames < 1 or block_frames & (block_frames - 1):
        raise ValueError(f'the block is a power of two samples; {block_frames} is not')
    wanted = (list(range(frf.num_records)) if records is None
              else [int(i) for i in records])
    if not wanted:
        raise ValueError('no FRF is picked, so the structure has nothing to play')
    lines = np.asarray(frf.abscissa, dtype=float)
    spacing, first = _even_lines(lines)
    drives, outputs = _rows(table)

    def said(i: int) -> str:
        return f'record {i + 1} ({frf.response_dof[i]} / {frf.reference_dof[i]})'

    # each record as (record, response DOF and its sign, its quantity, reference DOF
    # and its sign, its quantity)
    held = []
    for i in wanted:
        if not 0 <= i < frf.num_records:
            raise ValueError(f'the FRFs have {count_of(frf.num_records, "record")}; there is no '
                             f'record {i + 1}')
        if frf.ordinate_dim[i] == UNKNOWN:
            raise ValueError(f'{said(i)} has no declared units, so its scale is not '
                             'known; declare its units first')
        out, into = channel_quantities(frf.ordinate_dim[i])
        response, response_sign = _split_sign(str(frf.response_dof[i]))
        reference, reference_sign = _split_sign(str(frf.reference_dof[i]))
        held.append((i, response, response_sign, out, reference, reference_sign, into))

    # what the FRFs at each drive's DOF are per unit of
    kinds = []
    for drive in drives:
        base = _split_sign(drive.dof)[0]
        found = sorted({into for _i, _r, _s, _q, reference, _t, into in held
                        if reference == base})
        if not found:
            references = ', '.join(sorted({r[4] for r in held}))
            raise ValueError(
                f"the FRFs have no reference at {base}, the DOF of channel {drive.channel}'s "
                f'drive; their references are at {references}')
        if len(found) > 1:
            raise ValueError(f'the FRFs at {base} are per unit of {" and of ".join(found)}; '
                             'a drive is one of them, so pick the records of one')
        if found[0] not in REFERENCE_QUANTITIES:
            raise ValueError(f'the FRFs at {base} are per unit of {found[0]}; a '
                             "structure's drive is a force or the drive voltage")
        kinds.append(found[0])
    if len(set(kinds)) > 1:
        listed = ', '.join(f'a {quantity} at {_split_sign(drive.dof)[0]}'
                           for drive, quantity in zip(drives, kinds, strict=True))
        raise ValueError(f'the FRFs are referenced to {listed}; a structure is made from '
                         'FRFs per unit force or per volt of drive, not both')
    reference = kinds[0]
    if reference == 'force':
        if force_per_volt is None:
            raise ValueError('the FRFs are per unit force, so the structure needs the force '
                             'a volt of drive makes; give the force per volt')
        per_volt = _per_drive(force_per_volt, len(drives)) * si_factor(force_unit, 'force')
    else:
        if force_per_volt is not None:
            raise ValueError('the FRFs are per volt of drive already; a force per volt '
                             'has nothing to scale, so leave it out')
        per_volt = np.ones(len(drives))

    matrix = np.zeros((first + len(lines), len(outputs), len(drives)), dtype=complex)
    for i, row in enumerate(outputs):
        base, sign = _split_sign(row.dof)
        unit = si_factor(row.unit, row.quantity)
        found = [[(record, response_sign * reference_sign)
                  for record, response, response_sign, out, at, reference_sign, _into in held
                  if response == base and out == row.quantity
                  and at == _split_sign(drive.dof)[0]]
                 for drive in drives]
        own = [j for j, drive in enumerate(drives) if _split_sign(drive.dof)[0] == base]
        if not any(found) and row.quantity == 'force' and reference == 'force' and own:
            # the gauge at a drive: the force the drive makes, as a plant from modes reads it
            matrix[:, i, own[0]] = (sign * _split_sign(drives[own[0]].dof)[1]
                                    * per_volt[own[0]] / unit)
            continue
        for j, records_here in enumerate(found):
            if not records_here:
                others = sorted({out for _i, response, _s, out, *_rest in held
                                 if response == base and out != row.quantity})
                there = (f'; at {base} they hold {" and ".join(others)}' if others else '')
                raise ValueError(
                    f'the FRFs have no {row.quantity} at {base} for the reference at '
                    f'{_split_sign(drives[j].dof)[0]}, which channel {row.channel} reads '
                    f"from channel {drives[j].channel}'s drive{there}")
            if len(records_here) > 1:
                a, b = records_here[0][0], records_here[1][0]
                raise ValueError(
                    f'{said(a)} and {said(b)} are both the {row.quantity} at {base} for the '
                    f'reference at {_split_sign(drives[j].dof)[0]}; pick one')
            record, turned = records_here[0]
            values = np.asarray(frf.ordinate[record], dtype=complex)
            if not np.all(np.isfinite(values)):
                at = int(np.flatnonzero(~np.isfinite(values))[0])
                raise ValueError(f'{said(record)} is not finite at {lines[at]:.6g} Hz, '
                                 'so the structure cannot be played')
            # the stored values are SI: per newton they are scaled by the drive's
            # newtons per volt, and each output is put in its own unit
            matrix[first:, i, j] = values * (sign * turned * _split_sign(drives[j].dof)[1]
                                             * per_volt[j] / unit)
    if not np.any(matrix):
        raise ValueError('every FRF the table reads is zero, so the structure would '
                         'not respond')
    plant = FrfPlant(name=name, outputs=outputs, drives=drives, df_hz=spacing,
                     matrix=matrix, first_line=first, reference=reference,
                     block_frames=int(block_frames),
                     transport_delay_samples=int(transport_delay_samples),
                     noise_rms=float(noise_rms), noise_seed=noise_seed)
    if sample_rate is not None:
        if not (np.isfinite(sample_rate) and sample_rate > 0.0):
            raise ValueError('the sample rate is above 0 Hz')
        plant.played_samples(sample_rate)
    return plant
