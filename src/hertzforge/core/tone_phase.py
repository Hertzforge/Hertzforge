"""The phase of a sine tone between the controls of a test, as an event's
records have it.

A record holds its channels on one clock, so the angle of a tone at one
control against another can be read from it. Each frame of the record gives
that angle, and a record is used where its frames agree. Several records are
used where they agree with one another. Agreement is one number, the circular
standard deviation of the angles, and the limit on it, `PHASE_SPREAD`, is this
project's own. Where no record gives a phase, or the records disagree, there is
none to write: the tone is written in phase, and whoever writes it says that
this was assumed.

A positive angle leads: a control written at +50 degrees reaches its crest 50
degrees before the first.

A sine specification has no place of its own for where a phase came from, so
`phased` says it in the comment, a line for each tone, and `phases_told` reads
it back.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from .sine import SineSweepSpecification, SineTone

#: the most the angles of one tone may spread, as their circular standard
#: deviation in degrees, within a record and across records; this project's own
PHASE_SPREAD = 20.0
#: frames read at a time
_FRAMES = 64
_LINE = re.compile(r'(.*): phase between controls (?:measured in (.*)|assumed)')


@dataclass(frozen=True)
class RecordPhase:
    """A tone's angle at each control in one record, degrees from the first
    control, and the widest any of them spreads from frame to frame. None in
    `degrees` where the record has no tone at every control."""

    name: str
    degrees: tuple[float, ...] | None = None
    spread: float | None = None

    @property
    def steady(self) -> bool:
        """Whether every control's angle holds from frame to frame."""
        return self.degrees is not None and self.spread is not None \
            and self.spread <= PHASE_SPREAD


@dataclass(frozen=True)
class TonePhase:
    """What the records together give: the angles to write, degrees from the
    first control, or None with `why` in words. `records` are the ones read
    and `spread` the widest any control's angle spreads across them, None for
    fewer than two. `apart` holds what `why` says of the records, as facts:
    those it is not steady within, or each with its angles."""

    controls: tuple[str, ...]
    degrees: tuple[float, ...] | None
    records: tuple[str, ...]
    spread: float | None = None
    why: str = ''
    apart: tuple[Any, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        """As a step records it."""
        return {'measured': self.degrees is not None, 'controls': list(self.controls),
                'degrees': None if self.degrees is None else [round(a, 3) for a in self.degrees],
                'records': list(self.records),
                'spread_deg': None if self.spread is None else round(self.spread, 3),
                'limit_deg': PHASE_SPREAD, 'why': self.why}


def _wrapped(angle: Any) -> Any:
    """Degrees above -180 and at most 180."""
    return 180.0 - np.mod(180.0 - np.asarray(angle, dtype=np.float64), 360.0)


def _spread(phasors: np.ndarray) -> np.ndarray:
    """The circular standard deviation, degrees, down the first axis of
    phasors, each weighed by its size; at most 180."""
    total = np.sum(np.abs(phasors), axis=0)
    with np.errstate(divide='ignore', invalid='ignore'):
        length = np.where(total > 0.0, np.abs(np.sum(phasors, axis=0)) / total, 0.0)
        out = np.degrees(np.sqrt(-2.0 * np.log(np.clip(length, 0.0, 1.0))))
    return np.minimum(out, 180.0)


def phase_in_record(name: str, history: Any, rows: Sequence[int], low: float, high: float,
                    frame: int) -> RecordPhase:
    """The angles of a tone that stands or moves between `low` and `high` Hz
    at the records `rows` of a time history, read in half-overlapped Hann
    frames of `frame` samples. A record of one frame has nothing to show the
    angle is steady with, and gives none."""
    rate = float(history.sample_rate)
    spacing = rate / frame
    first = max(int(np.ceil(low / spacing - 1.5)), 1)
    last = min(int(np.floor(high / spacing + 1.5)), frame // 2)
    data = np.real(np.asarray(history.ordinate)[list(rows)])
    starts = range(0, data.shape[1] - frame + 1, max(frame // 2, 1))
    if len(starts) < 2 or last < first:
        return RecordPhase(name)
    window = np.hanning(frame + 1)[:-1]
    lines = []
    for at in range(0, len(starts), _FRAMES):
        block = np.stack([data[:, s:s + frame] for s in starts[at:at + _FRAMES]])
        lines.append(np.fft.rfft(block * window, axis=-1)[..., first:last + 1])
    held = np.concatenate(lines)                             # frame, control, line
    # against the control that has the most of the tone, which reads the angle best
    strongest = int(np.argmax(np.sum(np.abs(held) ** 2, axis=(0, 2))))
    against = np.sum(held * np.conj(held[:, strongest:strongest + 1]), axis=-1)
    angle = np.degrees(np.angle(np.sum(against, axis=0)))
    return RecordPhase(name, tuple(float(a) for a in _wrapped(angle - angle[0])),
                       float(np.max(_spread(against))))


def phase_over_records(read: Sequence[RecordPhase], controls: Sequence[str]) -> TonePhase:
    """The angles the records agree on, their circular mean, or why there are
    none."""
    dofs = tuple(controls)
    good = [each for each in read if each.steady]
    if not good:
        moved = [each.name for each in read if each.degrees is not None]
        return TonePhase(dofs, None, (), why=(
            f'its phase between them is not steady within {_and(moved)}' if moved else
            'no record has it at every one of them'), apart=tuple(moved))
    phasors = np.exp(1j * np.radians([each.degrees for each in good]))
    names = tuple(each.name for each in good)
    apart = _spread(phasors) if len(good) > 1 else np.zeros(len(dofs))
    spread = float(np.max(apart)) if len(good) > 1 else None
    if spread is not None and spread > PHASE_SPREAD:
        k = int(np.argmax(apart))
        angles = ', '.join(f'{each.name} {_degrees(each.degrees[k])}' for each in good
                           if each.degrees is not None)
        return TonePhase(dofs, None, names, spread, (
            f'the records disagree on its phase at {dofs[k]} from {dofs[0]} ({angles})'),
            tuple((each.name, *(round(a) for a in each.degrees)) for each in good
                  if each.degrees is not None))
    mean = _wrapped(np.degrees(np.angle(np.sum(phasors, axis=0))))
    return TonePhase(dofs, tuple(float(a) for a in mean), names, spread)


def _degrees(angle: float) -> str:
    return f'{round(angle) + 0:.0f}°'


def _and(names: Sequence[str]) -> str:
    return names[0] if len(names) == 1 else f'{", ".join(names[:-1])} and {names[-1]}'


def said_of(phase: TonePhase) -> str:
    """The angles written and what they rest on, in words."""
    if phase.degrees is None:
        return f'in phase, which is assumed: {phase.why}'
    angles = ', '.join(f'{dof} {_degrees(angle)}' for dof, angle in
                       zip(phase.controls[1:], phase.degrees[1:], strict=True))
    held = f'{angles} from {phase.controls[0]}, measured in {_and(phase.records)}'
    if phase.spread is None:
        return (f'{held}: one record, so nothing says whether another would agree')
    return (f'{held}, which agree within {max(phase.spread, 0.1):.2g}° (limit '
            f'{PHASE_SPREAD:g}°, this project\'s own)')


def phased(spec: SineSweepSpecification, degrees: Sequence[Sequence[float] | None],
           measured_in: Sequence[str | None]) -> SineSweepSpecification:
    """A sine specification with an angle for each tone at each control, the
    same over its whole run, and in its comment where each came from. A tone
    with None for its angles is in phase, and with None for where they were
    measured they are said to be assumed; '' says nothing of them."""
    made, lines = [], []
    for tone, angles, where in zip(spec.tones, degrees, measured_in, strict=True):
        phase = np.zeros_like(tone.amplitude) if angles is None else np.tile(
            np.radians(np.asarray(angles, dtype=np.float64)), (len(tone.frequency), 1))
        made.append(SineTone(tone.name, tone.start_time, tone.frequency, tone.amplitude,
                             tone.segment_type, tone.segment_rate, phase, **tone.limits))
        if where != '':
            lines.append(f'{tone.name}: phase between controls '
                         + ('assumed' if where is None else f'measured in {where}'))
    comment = '\n'.join(filter(None, (without_phases(spec.comment), *lines)))
    return SineSweepSpecification(made, spec.response_dof, spec.ordinate_dim, spec.ordinate_unit,
                                  comment)


def phases_told(spec: Any) -> dict[str, str | None]:
    """What a sine specification's comment says of each tone's phase between
    its controls: the records it was measured in, or None for one assumed. A
    tone it says nothing of is not in it."""
    found = (_LINE.fullmatch(line) for line in str(getattr(spec, 'comment', '')).split('\n'))
    return {each[1]: each[2] for each in found if each}


def without_phases(comment: str) -> str:
    """A comment without what `phased` wrote in it."""
    return '\n'.join(line for line in comment.split('\n') if not _LINE.fullmatch(line))


def carried(spec: SineSweepSpecification, told: Mapping[str, str | None],
            controls: Sequence[str]) -> list[tuple[list[float] | None, str | None] | None]:
    """For each tone of a specification, its angles at `controls`, degrees
    from the first of them, with where they were measured as `phased` takes
    it. None for a tone it states no phase for at these controls: one of them
    is not in it, or the tone is in phase and nothing says why."""
    dofs = [str(dof) for dof in spec.response_dof]
    if any(dof not in dofs for dof in controls):
        return [None] * len(spec.tones)
    columns = [dofs.index(dof) for dof in controls]
    out: list[tuple[list[float] | None, str | None] | None] = []
    for tone in spec.tones:
        angles = np.degrees(tone.phase[:, columns])
        angles = _wrapped(angles - angles[:, :1])
        steady = bool(np.allclose(angles, angles[0], rtol=0.0, atol=1e-6))
        if tone.name in told:
            where = told[tone.name]
            out.append(None if not steady else
                       (None if where is None else [float(a) for a in angles[0]], where))
        elif steady and np.any(np.abs(angles) > 1e-6):
            out.append(([float(a) for a in angles[0]], ''))      # stated by whoever wrote it
        else:
            out.append(None)
    return out
