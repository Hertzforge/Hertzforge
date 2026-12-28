"""The spectrum a recorded random run was judged on, drawn as its controller held it.

A run keeps two readings of each control spectrum: the one loop's own (`values`, which the
analysis object holds, a few frames) and the control estimate (`composite`, averaged over the loops
to the setup's degrees of freedom), which the alarm and abort limits judge. One loop of a few frames
scatters past a limit the estimate is well inside, so a report that judged it disagreed with the
run's own verdict. A figure with a verdict is of the estimate; one loop's spectra are drawn as what
they are, judged by nothing."""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from .run_records import _array, _db, _number, record_of, stream

#: how a block asks for the run's own reading of its spectrum (its `judged`): the estimate against
#: its limits, the estimate over the same limits with nothing judged, or each control's one loop
VERDICT, SHOWN, CHANNELS = 'verdict', 'shown', 'channels'

#: what the curve an estimate is held to is called: with several controls the estimate is their
#: composite, and no channel's own
REQUIRED = 'Specification'


@dataclass(frozen=True)
class Estimate:
    """One kept record of a run's control estimate: the spectrum, as one record of the control the
    specification names first; which kept record it is, its level (dB) and whether it is the one
    judged; and what it was averaged over, in statistical degrees of freedom."""

    data: Any
    index: int
    level_db: float | None
    judged: bool
    degrees: float | None


def _kept_at(record: Any, lines: Sequence[Mapping[str, Any]]) -> tuple[int | None, bool]:
    """Which kept record a report reads, and whether the run judged it: the one its outcome names,
    else the last at full level, else the last at the highest level reached before its stop."""
    from ..io.run_convert import FULL_LEVEL
    from .run_readings import judged_something

    spectra = (record.outcome_summary or {}).get('spectra')
    named = spectra.get('record') if isinstance(spectra, Mapping) else None
    if isinstance(named, int) and 0 <= named < len(lines):
        return named, judged_something(record)
    why = [str(line.get('why') or '') for line in lines]
    full = [k for k, each in enumerate(why) if each == FULL_LEVEL]
    if full:
        return full[-1], False
    # the one kept at the end is of the drive already ramped down
    held = [(level, k) for k, line in enumerate(lines) if why[k] != 'end'
            and (level := _number(line.get('level_db'))) is not None]
    return (max(held)[1] if held else None), False


def estimate(name: str, objects: Mapping[str, Any],
             object_groups: Sequence[Mapping[str, Any]] | None = None) -> Estimate | None:
    """The control estimate of the run the spectrum `name` is of; None where the run kept none."""
    from ..units import si_transform

    measured = objects.get(name)
    record = record_of(objects, name, object_groups) if measured is not None else None
    if record is None:
        return None
    result = record.results.get(stream(name)) or {}
    held, lines = _array(record, stream(name), 'composite'), result.get('records') or []
    if held is None or held.ndim != 2 or len(held) != len(lines) \
            or held.shape[1] != measured.ordinate.shape[1]:
        return None
    k, judged = _kept_at(record, lines)
    if k is None:
        return None
    unit = next((str(each.get('unit') or '') for each in result.get('arrays') or ()
                 if each.get('name') == 'composite'), '')
    try:
        factor = si_transform(unit.replace('^', '**'))[0]
    except Exception:  # noqa: BLE001 - an unreadable unit gives no estimate, not a wrong one
        return None
    values = held[k].astype(float) * factor
    excluded = _array(record, stream(name), 'excluded')
    if excluded is not None and excluded.shape == held.shape:
        # the lines a tone or a narrowband has, which the floor's own verdict leaves out
        values = np.where(excluded[k] == 0, values, np.nan)
    data = copy.deepcopy(measured.kept([k]))
    data.ordinate = values[np.newaxis]
    level = _number(lines[k].get('level_db'))
    if hasattr(data, 'scale_db'):
        # the level is the run's to say, not the data's to be guessed from
        data.scale_db = 0 if level is None else round(-level)
    control = record.resolved.get('control')
    return Estimate(data, k, level, judged,
                    _number(control.get('control_dof')) if isinstance(control, Mapping) else None)


def _said(found: Estimate) -> str:
    """What the caption of an estimate says it is."""
    where = 'at full level' if not found.level_db else f'kept at {_db(found.level_db)}'
    return (f'the control estimate {where}'
            + ('' if found.judged else ', which the run did not judge'))


def _facts(found: Estimate) -> list[list[str]]:
    axis = np.asarray(found.data.abscissa, dtype=float)
    return [*([['Averaging', f'{found.degrees:g} degrees of freedom']] if found.degrees else []),
            *([['Resolution', f'{axis[1] - axis[0]:g} Hz']] if axis.size > 1 else [])]


def judged_plot(block: Mapping[str, Any], objects: Mapping[str, Any], us: Any,
                object_groups: Sequence[Mapping[str, Any]] | None) -> Any:
    """The figure of a plot block that asks for the run's own reading (`judged`); None where the
    run kept no estimate, which the caller then draws as any other spectrum."""
    from . import _plot_block

    name = str(block.get('source') or '')
    found = estimate(name, objects, object_groups)
    if found is None:
        return None
    if block['judged'] == CHANNELS:
        record = record_of(objects, name, object_groups)
        measured = objects[name]
        count = len(record.results[stream(name)]['records'])
        # channel-major: each control's kept records together, in the order they were kept
        rows = range(found.index, measured.num_records, count)
        plain = {key: value for key, value in block.items() if key != 'specification'}
        return _plot_block(plain, measured.kept(list(rows)), objects, us)
    shown = block['judged'] == SHOWN
    said = _said(found) if not shown else _said(found).replace('the control estimate', 'one reading')
    caption = f'{block.get("caption", "")} — {said}'.strip(' —')
    built = _plot_block({**block, 'caption': caption, 'channel': None}, found.data, objects, us)
    if not isinstance(built, dict):
        return built
    for channel in built.get('channels') or ():
        # the channel's own label names the curve it is held to, beside the one measured
        channel['label'] = REQUIRED
        for readout in channel.get('readouts') or ():
            if readout['text'] in ('-0.0 dB', '+0.0 dB'):
                readout['text'] = '0.0 dB'
        if shown or not found.judged:
            for key in ('over', 'under', 'readouts'):
                channel.pop(key, None)
            channel['key'] = [each for each in channel.get('key') or ()
                              if not each[0].startswith('exceed')]
    if built.get('curves'):
        built['curves'][0]['label'] = REQUIRED
    # one reading is averaged over nothing
    built['facts'] = [each for each in _facts(found) if not (shown and each[0] == 'Averaging')]
    return built
