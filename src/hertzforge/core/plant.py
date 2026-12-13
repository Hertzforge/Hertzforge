"""A plant for the simulator, built from a project's own objects.

The simulator plays a plant it is given as a file (`docs/plant-file.md`):
its rows, and either modes or an FRF matrix. This module builds the modal
kind from a shape set at a channel table's rows, and writes the file.

The table is the one the test will run on, read as the control service
reads it (`io.run_convert.rows_from_channel_table`). Each enabled row
with the Drive flag is a drive of the plant, in volts, at the row's node
and direction. Every other enabled row is an output: an acceleration at
its DOF, or the force of the drive at its DOF, in the row's own unit.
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
many modes each touched:

- Every mode at or above `maximum_frequency` is left out. The simulator
  refuses a mode at or above half the run's sample rate, and so does
  this module when it is told the rate.
- Every mode below `rigid_frequency` is moved up to it. A rigid-body
  mode at 0 Hz has no filter the simulator can run; resting on a soft
  suspension at 1 Hz its acceleration above a few hertz is unchanged.
- A mode moved up that has no damping is given `RIGID_DAMPING`, which
  adds no peak at the suspension frequency.

A displacement or velocity row is refused: the file gives each mode one
response for every output, and that response is the acceleration's.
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
from .shapes import ShapeSet, _split_sign

#: the damping ratio a rigid-body mode with none is given when it is
#: moved up to the rigid frequency: the highest with no peak there
RIGID_DAMPING = float(np.sqrt(0.5))

#: the samples every path of a plant with a fitted band is delayed by,
#: the file's own count when `discretization.delay` is left out
FITTED_DELAY_SAMPLES = 4

#: the quantities an output of a modal plant reads
OUTPUT_QUANTITIES = ('acceleration', 'force')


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


@dataclass
class ModalPlant:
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

    def summary(self) -> str:
        """One line on what the plant holds, for a status line."""
        said = (f'{len(self.frequency)} modes, {len(self.drives)} drives, '
                f'{len(self.outputs)} outputs')
        if self.lifted:
            said += (f'; {self.lifted} mode{"s" * (self.lifted != 1)} '
                     f'moved up to {self.frequency.min():.4g} Hz')
        if self.dropped:
            said += (f'; {self.dropped} mode{"s" * (self.dropped != 1)} '
                     'above the maximum frequency left out')
        units = ', '.join(dict.fromkeys(row.unit for row in self.outputs))
        return f'{said}; outputs in {units} per volt'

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
        and no delay.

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
        if self.noise_seed is not None:
            said['noise_seed'] = int(self.noise_seed)
        return said

    def write(self, path: str | os.PathLike) -> str:
        """Write the plant file at `path` and return the SHA-256 of its
        bytes, which `station.select` names the file by."""
        data = json.dumps(self.as_file(), indent=1).encode('utf-8')
        Path(path).write_bytes(data)
        return hashlib.sha256(data).hexdigest()


def _per_drive(force_per_volt: float | Sequence[float], drives: int) -> np.ndarray:
    values = np.atleast_1d(np.asarray(force_per_volt, dtype=float))
    if values.ndim != 1 or len(values) not in (1, drives):
        raise ValueError(f'force per volt is one value or one for each of the '
                         f'{drives} drives, in table order; {values.size} were given')
    if not np.all(np.isfinite(values)) or np.any(values <= 0.0):
        raise ValueError('force per volt is a positive number for every drive')
    return np.broadcast_to(values, (drives,)).astype(float)


def modal_plant(shapes: ShapeSet, table: ChannelTable, *,
                force_per_volt: float | Sequence[float],
                force_unit: str = 'N',
                name: str = 'Plant',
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
        plant's drives and its other enabled rows the outputs, each in
        table order. A table without the controller's columns has no
        Drive row, and is refused for that.
    force_per_volt : float or sequence of float
        The force a volt of drive puts on the structure, in
        `force_unit`: one value for every drive, or one for each in
        table order. It has no default.
    force_unit : str, default 'N'
        The unit `force_per_volt` is in.
    name : str, default 'Plant'
        The plant's name, which a run's record states.
    maximum_frequency : float, optional
        Modes at or above this frequency, in Hz, are left out. Every
        mode is kept when omitted.
    rigid_frequency : float, default 1.0
        Modes below this frequency, in Hz, are moved up to it.
    sample_rate : float, optional
        The sample rate the plant will be played at, in Hz. When given,
        a kept mode or a fitted band at or above half of it is refused
        here, as the simulator would refuse it at the start of the run.
    band_hz : float, optional
        The top of the band, in Hz, that each mode's filter is fitted
        over, below half the run's sample rate. When omitted the plant
        uses the file's plain filter, which reads low near half the
        sample rate.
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
        or holds a value that is not finite; if the table has no
        enabled Drive row or no enabled output;
        if a row has no node or direction, a Drive row is not in volts,
        two drives or two outputs of one type share a DOF, an output is
        not an acceleration or a force, or a force row has no drive at
        its DOF; if the set has no coefficient at a row's DOF; if a
        kept mode above the rigid frequency has no damping; if the
        maximum frequency leaves out every mode; if a kept mode or the
        fitted band is at or above half the sample rate given; or if a
        setting is out of range.
    """
    from ..io.run_convert import rows_from_channel_table

    if shapes.is_complex or np.iscomplexobj(shapes.modal_mass):
        raise ValueError('the shape set is complex; a plant here is built '
                         'from real modes')
    if not shapes.units_defined:
        raise ValueError('the shape set has no mass unit, so the plant '
                         'would have no physical scale; declare it first')
    if shapes.unscaled:
        raise ValueError('the shape set was fitted with no drive point, so '
                         'its modal masses are a convention, not a scale')
    if int(transport_delay_samples) != transport_delay_samples or transport_delay_samples < 0:
        raise ValueError('the transport delay is a whole number of samples, 0 or more')
    if not np.isfinite(noise_rms) or noise_rms < 0.0:
        raise ValueError('the noise is a standard deviation, 0 or more')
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
    sent = [row for row in rows_from_channel_table(table) if row['enabled']]
    if not any(row['role'] == 'drive' for row in sent):
        raise ValueError('the table has no enabled Drive row, so the plant has '
                         'nothing to drive it; mark each shaker output as a drive')
    drives: list[PlantRow] = []
    outputs: list[PlantRow] = []
    for row in sent:
        number = row['index']
        node, direction = row.get('node'), str(row.get('direction', '')).strip()
        if node is None or not direction:
            raise ValueError(f'channel {number} has no node or direction, and a '
                             "plant's rows are found by them")
        dof = f'{node}{direction}'
        if row['role'] == 'drive':
            if row['units'] != 'V':
                raise ValueError(f'channel {number} is a drive in {row["units"]}; '
                                 'a drive here is in V')
            if any(_split_sign(d.dof)[0] == _split_sign(dof)[0] for d in drives):
                raise ValueError(f'channel {number} is a second drive at '
                                 f'{_split_sign(dof)[0]}; a plant has one drive at a DOF')
            drives.append(PlantRow(dof, '', 'V', number))
            continue
        quantity = str(row.get('channel_type', '')).strip()
        if not quantity:
            raise ValueError(f'channel {number} has no type, so the plant cannot tell '
                             'what it reads; set its type to acceleration or force')
        if quantity not in OUTPUT_QUANTITIES:
            raise ValueError(
                f'channel {number} is a {quantity}; a plant from modes reads '
                "accelerations and its drives' forces")
        if any(o.dof == dof and o.quantity == quantity for o in outputs):
            raise ValueError(f'channel {number} is a second {quantity} at {dof}')
        # refuses a unit that is not of the row's type, by name
        si_factor(row['units'], quantity)
        outputs.append(PlantRow(dof, quantity, row['units'], number))
    if not outputs:
        raise ValueError('the table has no enabled row but its drives, so the '
                         'plant has nothing to read')
    per_volt = _per_drive(force_per_volt, len(drives)) * si_factor(force_unit, 'force')

    keep = np.ones(shapes.num_shapes, dtype=bool)
    if maximum_frequency is not None:
        keep = shapes.frequency < float(maximum_frequency)
        if not keep.any():
            raise ValueError(
                f'a maximum of {maximum_frequency:g} Hz drops every mode; '
                f'the lowest is at {shapes.frequency.min():.4g} Hz')
    frequency = shapes.frequency[keep].astype(float)
    if nyquist is not None and frequency.max() >= nyquist:
        over = frequency >= nyquist
        raise ValueError(
            f'{int(over.sum())} mode{"s" * int(over.sum() != 1)} of the set, the lowest '
            f'at {frequency[over].min():.6g} Hz, are at or above the Nyquist frequency, '
            f'{nyquist:g} Hz, of a run at {sample_rate:g} Hz; set the maximum '
            'frequency below it to leave them out')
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
                             "a plant from modes reads its drives' forces only")
        residual[i, at[0]] = sign * _split_sign(drives[at[0]].dof)[1] * per_volt[at[0]] / unit
    if not (np.all(np.isfinite(drive_shape)) and np.all(np.isfinite(output_shape))
            and np.all(np.isfinite(frequency)) and np.all(np.isfinite(zeta))):
        raise ValueError('the shape set holds a value that is not finite at the '
                         "table's DOFs, so the plant cannot be played")
    return ModalPlant(name=name, outputs=outputs, drives=drives, frequency=frequency,
                      q=1.0 / (2.0 * zeta), drive_shape=drive_shape,
                      output_shape=output_shape, residual=residual,
                      band_hz=None if band_hz is None else float(band_hz),
                      transport_delay_samples=int(transport_delay_samples),
                      noise_rms=float(noise_rms), noise_seed=noise_seed,
                      lifted=int(np.count_nonzero(rigid)),
                      dropped=int(np.count_nonzero(~keep)))
