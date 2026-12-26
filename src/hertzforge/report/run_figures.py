"""The figures and tables a run's report reads through its run record: the drives at full level,
the control matrix a run kept against its specification, and a shock run's pulses, each at the
level it was fired at.

The record's lines say which loop or pulse each kept spectrum is of and at which level
(`RunRecord.results`); an analysis object holds the spectra under labels alone. What a line is, is
said by its pattern and named under its figure, and a verdict by its word, never by a color."""

from __future__ import annotations

import copy
import math
import re
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from .run_records import _number, record_of, stream

#: the patterns of the drives a figure names, the one with the highest rms first
PATTERNS = ('', 'dashed', 'dash-dot', 'dotted')
#: the most pairs of controls the cross-term table names; the rest are counted. This project's own
#: choice, what is left of a printed page under a grid
MOST_PAIRS = 20
#: the most controls the matrix is laid out as a grid for, what a printed page is wide enough for
MOST_ACROSS = 8


def _lines(record: Any, name: str) -> list[Mapping[str, Any]]:
    held = (record.results.get(stream(name)) or {}).get('records') if record is not None else None
    return [line for line in held or () if isinstance(line, Mapping)]


def level_words(level: float) -> str:
    """'at -6 dB', 'at 0 dB'."""
    return f'at {round(float(level), 6) + 0.0:g} dB'


# ---- a shock run's pulses ---------------------------------------------------------

def at_full_level(measured: Any, name: str, objects: Mapping[str, Any],
                  object_groups: Sequence[Mapping[str, Any]] | None = None) -> tuple[Any, str]:
    """(the shock spectra of a run with each pulse raised by as much as it was fired under full
    level, what a caption says of it): a pulse of the ladder is judged against its target at its
    own level, which is the full-level target against the raised spectrum. The spectra themselves
    and '' where no record says what level each was fired at, or all were fired at full level."""
    labels = getattr(measured, 'block', None)
    record = record_of(objects, name, object_groups) if labels is not None else None
    events = list(dict.fromkeys(labels or ()))
    levels = [_number(line.get('level_db')) for line in _lines(record, name)]
    if not events or len(levels) != len(events) or None in levels or not any(levels):
        return measured, ''
    at = dict(zip(events, levels, strict=True))
    raised = copy.copy(measured)
    raised.ordinate = np.array([np.asarray(row) * 10.0 ** (-at[label] / 20.0) for row, label
                                in zip(measured.ordinate, labels, strict=True)])
    raised.block = [f'{label} {level_words(at[label])}' for label in labels]
    return raised, ('each pulse is read against the target at the level it was fired at, by '
                    'raising it to full level')


def ladder_text(record: Any) -> str:
    """'1 pulse at -6 dB, 1 passed; 2 pulses at 0 dB, 2 passed': the pulses fired and passed at
    each level, in the order the levels were first fired at."""
    held: dict[str, list[bool]] = {}
    for line in _lines(record, 'pulses'):
        level = _number(line.get('level_db'))
        if level is not None:
            held.setdefault(level_words(level), []).append(line.get('passed') is True)
    if not held:
        return 'no pulse in the run record'
    return '; '.join(f'{len(each)} pulse{"s" * (len(each) != 1)} {level}, {sum(each)} passed'
                     for level, each in held.items())


def pulses_table(record: Any) -> tuple[list[str], list[list[str]]] | None:
    """Every pulse of a MIMO Shock run: its level, its verdict, the controls that failed it, its
    largest error and how far apart in time the controls peaked, as the controller judged them."""
    from .run_records import _array

    lines = _lines(record, 'pulses')
    error, passed, spread = (_array(record, 'pulses', name) for name in (
        'error', 'control_passed', 'arrival_spread'))
    if not lines or error is None or passed is None or len(error) != len(lines):
        return None
    controls = (record.resolved.get('channels') or {}).get('controls') or []
    labels = [str(c.get('description') or c.get('label') or f'control {k + 1}')
              for k, c in enumerate(controls) if isinstance(c, Mapping)]
    if len(labels) != error.shape[1]:
        labels = [f'control {k + 1}' for k in range(error.shape[1])]
    rows = []
    for k, line in enumerate(lines):
        failed = [label for label, held in zip(labels, passed[k], strict=True) if not held]
        found = np.where(np.isfinite(error[k]), np.abs(error[k]), -1.0)
        worst = int(np.argmax(found))
        level = _number(line.get('level_db'))
        rows.append([str(k + 1), '' if level is None else level_words(level)[3:],
                     'passed' if line.get('passed') is True else 'not passed',
                     ', '.join(failed) or 'none',
                     f'{found[worst]:.2f} dB at {labels[worst]}' if found[worst] >= 0.0
                     else 'not recorded',
                     'not recorded' if spread is None else f'{max(1e3 * float(spread[k][0]), 0.001):.3g} ms'])
    return ['Pulse', 'Level', 'Verdict', 'Controls outside', 'Largest error',
            'Peaks apart in time'], rows


# ---- a MIMO Random run's drives ---------------------------------------------------

def drive_curves(drives: Any, records: Sequence[int], names: Sequence[str], us: Any,
                 rms: Sequence[float] | None = None) -> list[dict[str, Any]]:
    """The curves of the drives at one loop: each drive named with its rms and
    drawn in a pattern of its own where there are patterns enough, else the three of the highest
    rms, and the least and the most of the others at each line. `rms` is each drive's as the
    controller gives it, read off the spectra where it gives none."""
    from . import _decimate, _finite
    from .derivation_figures import least_and_most

    x = np.asarray(drives.display_abscissa(us), float)
    levels = np.real(np.asarray(drives.display_ordinate(us, list(records))))
    if rms is None or len(rms) != len(records):
        rms = np.sqrt(np.clip(levels, 0.0, None).sum(axis=1)
                      * (x[1] - x[0] if x.size > 1 else 1.0))
    order = [int(k) for k in np.argsort(-np.asarray(rms), kind='stable')]
    named = order if len(order) <= len(PATTERNS) else order[:len(PATTERNS) - 1]
    drawn = [(f'{names[k]}, {rms[k]:.3g} V rms', x, levels[k], PATTERNS[n], n)
             for n, k in enumerate(named)]
    if others := order[len(named):]:
        drawn += [(f'The {end} of the other {len(others)} drives', *line, PATTERNS[-1], len(named))
                  for end, line in zip(('least', 'most'), least_and_most(
                      [(x, levels[k]) for k in others]), strict=True)]
    curves = []
    for label, at, y, dash, color in drawn:
        with np.errstate(divide='ignore', invalid='ignore'):
            cx, cy = _decimate(at, np.where(y > 0.0, np.log10(np.maximum(y, 1e-300)), np.nan))
        curves.append({'label': label, 'x': _finite(cx), 'y': _finite(cy), 'color': color,
                       'dash': dash, 'role': 'measured'})
    return curves


def drives_block(block: Mapping[str, Any], drives: Any, objects: Mapping[str, Any], us: Any,
                 object_groups: Sequence[Mapping[str, Any]] | None = None
                 ) -> dict[str, Any] | None:
    """The `run_drives` mode: the drives in force at the last loop of a MIMO Random run at the
    highest level it came to, on one plot."""
    from ..io.run_convert import record_label
    from . import _axis_text
    from .run_records import _drive_labels

    record = record_of(objects, block['source'], object_groups)
    k = last_loop(_lines(record, block['source']))
    if k is None or getattr(drives, 'block', None) is None:
        return None
    line = _lines(record, block['source'])[k]
    label = record_label(line, k)
    records = [i for i, held in enumerate(drives.block) if held == label]
    if not records:
        return None
    curves = drive_curves(drives, records, _drive_labels(record, len(records)), us,
                                  line.get('drive_rms'))
    level = level_words(line['level_db'])
    return {'kind': 'plot', 'logy': True, 'x': curves[0]['x'], 'curves': curves,
            'caption': f'{block.get("caption", "")}: loop {line.get("loop_index", k + 1)}, '
                       f'the last {level}',
            'xlabel': f'frequency [{us.label_text("frequency")}]',
            'ylabel': _axis_text(drives, us, records[0])}


def last_loop(lines: Sequence[Mapping[str, Any]]) -> int | None:
    """Which of the loops a MIMO Random run kept is the last at the highest level it came to; None
    where the lines give no level."""
    levels = [_number(line.get('level_db')) for line in lines]
    held = [level for level in levels if level is not None]
    return max(k for k, level in enumerate(levels) if level == max(held)) if held else None


# ---- the control matrix -----------------------------------------------------------

def _averages(record: Any, line: Mapping[str, Any]) -> float | None:
    """How many averages a loop's matrix holds: its frames, over as many loops as the estimate
    remembers, or as had run by then. None where the setup does not say."""
    held = record.resolved.get('estimation')
    frames, memory, loop = (_number(each) for each in (
        *((held.get('frames_per_loop'), held.get('memory_loops'))
          if isinstance(held, Mapping) else (None, None)), line.get('loop_index')))
    return None if None in (frames, memory, loop) else frames * max(1.0, min(memory, loop))


def _squared(data: Any) -> Any:
    """A matrix with a cross term's dimension written one way: a control matrix as a run keeps it
    says 'acceleration*acceleration/frequency' and a specification 'acceleration**2/frequency',
    which the comparison reads as two quantities and refuses."""
    held = copy.copy(data)
    held.ordinate_dim = [re.sub(r'^(\w+)\*\1/', r'\1**2/', str(each)) for each in data.ordinate_dim]
    return held


def _loop_words(lines: Sequence[Mapping[str, Any]], k: int) -> str:
    """'loop 11, the last loop at full level', from why the matrix was kept."""
    from ..io.run_convert import record_label

    return (f'loop {lines[k].get("loop_index", k + 1)}, the {lines[k].get("why")}'
            if lines[k].get('why') else record_label(lines[k], k))


def _at_level(lines: Sequence[Mapping[str, Any]], spectra: Sequence[Mapping[str, Any]]
              ) -> int | None:
    """Which of the matrices a run kept is the last at the highest level it came to, by the level
    its spectra (`spectra`) give for the same loop: the last loop a run keeps is recorded as it
    stops, under level. A loop with no level given is taken as at level."""
    last = last_loop(spectra)
    if last is None:
        return len(lines) - 1
    top = spectra[last]['level_db']
    level = {each.get('loop_index'): each.get('level_db') for each in spectra}
    held = [k for k, line in enumerate(lines) if level.get(line.get('loop_index'), top) == top]
    return held[-1] if held else None


def _matrix(block: Mapping[str, Any], held: Any, objects: Mapping[str, Any],
            object_groups: Sequence[Mapping[str, Any]] | None) -> tuple[Any, Any, str, str] | None:
    """The comparison of the matrix a run kept, whose cross terms are read, the one whose levels
    are read, and which loop each is of; None where the two cannot be compared.

    `as_run` reads the last matrix kept at the highest level the run came to, and the levels from
    the control spectra (`measured`) at the last loop at that level, as the report's other control
    errors are. Without it both are the last matrix kept."""
    from ..core.matrix_comparison import compare_matrix
    from ..io.run_convert import record_label

    specification = objects.get(block.get('specification') or '')
    record = record_of(objects, block['source'], object_groups)
    lines = _lines(record, block['source'])
    if specification is None or not lines:
        return None
    spectra_name = str(block.get('measured') or '')
    spectra = _lines(record, spectra_name) if block.get('as_run') and spectra_name else []
    k = _at_level(lines, spectra) if spectra else len(lines) - 1
    if k is None:
        return None
    label = record_label(lines[k], k)
    records = [i for i, each in enumerate(held.block or ()) if each == label]
    if not records:
        return None
    held = _squared(held)
    if (averages := _averages(record, lines[k])) is not None:
        held.statistical_dof = np.full(held.num_records, 2.0 * averages)
    # a run's spectra are kept as referred to full level
    scale = {'scale_db': 0.0} if block.get('as_run') else {}
    try:
        judged = compare_matrix(_squared(specification), held, measured_records=records, **scale)
        last = last_loop(spectra)
        if last is None:
            return judged, judged, _loop_words(lines, k), _loop_words(lines, k)
        measured = objects.get(spectra_name)
        label = record_label(spectra[last], last)
        rows = [i for i, each in enumerate(getattr(measured, 'block', None) or ()) if each == label]
        spectra_held = _squared(measured)
        if spectra_held.reference_dof is None:      # an autospectrum each, which says no reference
            spectra_held.reference_dof = spectra_held.response_dof
        levels = compare_matrix(_squared(specification), spectra_held, measured_records=rows,
                                **scale)
    except ValueError:
        return None
    at = level_words(spectra[last]['level_db'])
    loop, matrix = (each.get('loop_index') for each in (spectra[last], lines[k]))
    said = f'loop {loop}, the last {at}'
    if loop == matrix:
        return judged, levels, said, said
    kept = f'loop {matrix}, the last matrix the run kept at that level'
    return (judged, levels, f'the levels at {said}, and the cross terms at {kept}',
            f'loop {matrix}, the last matrix the run kept {at}')


#: a judged cell of the grid in words of its own: 'in, +0.2 dB' reads as inches
STATES = {'in': 'within', 'out': 'outside'}


def _verdict(judged: Any, pair: Any, reading: str) -> str:
    """'in: 0 of 941 lines past ±0.10', or why it was not judged; which lines are set aside for
    their scatter the caption says once for all."""
    words = pair.words(reading, judged.coherence_tolerance, judged.phase_tolerance,
                       judged.coherence_floor).removeprefix(f'{reading} ')
    return re.sub(r'(set aside): the tolerance is inside .* averages', r'\1 for scatter', words)


#: a band of fewer lines than this reads the grid's levels high enough to say so
FEW_LINES = 20


def _grid_rule(levels: Any) -> str:
    """The rule the grid's levels are given by, which is not the run's tolerance at each line, and
    how high a narrow band reads: the measured level takes in the whole of its end lines, the
    specification's ends at the middle of them."""
    from ..core.compliance import ERROR_DB, LINES_PERCENT

    said = (f'. A level is within where its rms error is within {ERROR_DB:g} dB and no more than '
            f'{LINES_PERCENT:g} % of its lines are past the abort limits; the run\'s own tolerance, '
            'given under The Run, is held at each line')
    read = [level.result for level in levels.levels if level.result and level.result.get('lines')]
    lines = np.asarray(levels.frequency, float)
    if not read or max(each['lines'] for each in read) >= FEW_LINES or lines.size < 2:
        return said
    low, high = read[0]['band']
    whole = read[0]['lines'] * float(np.median(np.diff(lines)))
    if high <= low or (over := 10.0 * math.log10(whole / (high - low))) < 0.05:
        return said
    return (f'{said}. On a band of {read[0]["lines"]} lines the grid\'s levels read high by about '
            f'{over:.1f} dB: the run\'s own judgment is the one to go by')


def matrix_block(block: Mapping[str, Any], held: Any, objects: Mapping[str, Any],
                 object_groups: Sequence[Mapping[str, Any]] | None = None
                 ) -> dict[str, Any] | None:
    """The `matrix_grid` and `cross_terms` tables of a run's control matrix: a cell a pair of
    controls with its verdict in words, and each cross term's two readings, those out first."""
    found = _matrix(block, held, objects, object_groups)
    if found is None:
        return None
    judged, levels, loop, matrix_loop = found
    n = judged.size
    if block['form'] == 'matrix_grid':
        if n > MOST_ACROSS:
            return None
        rows = []
        for i in range(n):
            cells = [judged.channels[i]]
            for j in range(n):
                if i == j:
                    level = levels.levels[i]
                    error = _number(level.result.get('difference_db')) if level.result else None
                    state = STATES.get(level.state, level.state)
                    cells.append(state if error is None else f'{state}, {error:+.1f} dB')
                    continue
                pair, reading = judged.pair(i, j), 'coherence' if i < j else 'phase'
                percent = _number(getattr(pair, f'{reading}_percent'))
                state = getattr(pair, f'{reading}_state')
                state = STATES.get(state, state)
                cells.append(state if percent is None else f'{state}, {percent:.0f} %')
            rows.append(cells)
        return {'kind': 'table', 'headers': ['Control', *judged.channels], 'rows': rows,
                'caption': f'{block["caption"]}: {loop}. On the diagonal each level with its rms '
                           'error; above it each pair\'s coherence and below it its phase, with '
                           'the share of the lines judged that is past its tolerance'
                           + (_grid_rule(levels) if block.get('says_rule') else '')}
    averages = next((pair.averages for pair in judged.pairs if pair.averages), None)
    said = ('. The run does not say how many averages the matrix holds, so no line is set aside '
            'for the scatter of its estimate' if averages is None else
            f', at the lines where that is more than the scatter of {averages:g} averages')
    order = {'out': 0, 'in': 1}
    pairs = sorted(judged.pairs, key=lambda pair: (order.get(pair.state, 2), -max(
        (each for each in (pair.coherence_percent, pair.phase_percent) if math.isfinite(each)),
        default=0.0)))
    # of one pair too many it is named, not counted
    shown = pairs if len(pairs) <= MOST_PAIRS + 1 else pairs[:MOST_PAIRS]
    rows = [[pair.label, _verdict(judged, pair, 'coherence'),
             _verdict(judged, pair, 'phase')] for pair in shown]
    if rest := pairs[len(shown):]:
        count = {state: sum(pair.state == state for pair in rest) for state in ('out', 'in')}
        words = (f'{count["out"]} out, {count["in"]} in, '
                 f'{len(rest) - sum(count.values())} not judged')
        rows.append([f'The other {len(rest)} pairs', words, '-'])
    return {'kind': 'table', 'headers': ['Pair', 'Coherence', 'Phase'], 'rows': rows,
            'caption': f'{block["caption"]}: {matrix_loop}. Coherence within '
                       f'{judged.coherence_tolerance:g} and, where the coherence specified is '
                       f'{judged.coherence_floor:g} or more, phase within '
                       f'{judged.phase_tolerance:g} degrees{said}'}
