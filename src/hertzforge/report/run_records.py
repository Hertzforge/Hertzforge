"""What a report reads from a run record.

A run the control service recorded arrives in a project with its
`RunRecord` (`core.run_record`), linked to the run's objects through one
object group (`io.run_convert`). The record holds what a report would
otherwise have to infer from file names and signal levels: who ran the
test, on which article, to which document and clause; every level
change, hold, alarm, trip and operator action the controller logged,
with its time; how the run ended and in which words; and the counts the
test keeps (pulses, plays, control loops, recordings).

`facts` reads those out of one record as `RunFacts`, in words a report
can print. Nothing is invented: a fact the record does not hold is said
to be not in the run record, never filled in from elsewhere without
saying so: the one place is the project's own details, for the article
and the operator (`with_the_projects`), and their words say it. A
simulated run is labeled SIM. `record_of` finds the record a time
history belongs to, and `field_value` answers the live references a
report's text makes to a record (`{{@basis:RunRecord.operator}}`), so a
template's words fill themselves in from whichever run the project
holds.

The module-specific readings (`condition`, `drive_prediction`, the
Mixed Mode parts' levels, the Explorer survey, the Recorder's
recordings) read the record's own arrays and descriptions, each with
the unit the folder wrote, and say plainly when the record has none.
"""

from __future__ import annotations

import datetime as _dt
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from hertzforge.core import project_details
from hertzforge.core.ranges import low_to_high

#: what a fact the record does not hold reads as
NOT_RECORDED = 'not in the run record'

#: each test by the name a report gives it
TEST_NAMES = {'random': 'Random', 'mimo_random': 'MIMO Random', 'sine': 'Sine',
              'mixed': 'Mixed Mode', 'classical_shock': 'Classical Shock',
              'srs': 'SRS Shock', 'twr': 'Time Waveform Replication',
              'mimo_shock': 'MIMO Shock', 'explorer': 'Explorer',
              'recorder': 'Recorder', 'playback': 'Playback',
              'modal_test': 'Modal Test', 'mimo_twr': 'MIMO Time Waveform Replication',
              'model_finder': 'Model Finder'}

#: and the tests a report made before had no name for, whose own word it goes on giving
TEST_TYPES = {**TEST_NAMES, 'mimo_sine': 'MIMO Sine', 'mimo_mixed': 'MIMO Mixed Mode'}

#: how a run ended, in words; an outcome not here is printed as written
OUTCOMES = {'completed': 'completed', 'aborted': 'aborted',
            'operator_stop': 'stopped on command',
            'law_fault': 'stopped: the control law faulted',
            'reset': 'reset before start', 'cleared': 'cleared before start',
            'held': 'held', 'stopped': 'stopped',
            'run_panicked': 'stopped by a fault in the control service',
            'run_not_started': 'not started', 'source_failed': 'stopped when the drive source failed'}

#: the end's summary counts a report prints, in the order it prints them
SUMMARY_COUNTS = (('loops', 'control loop', 'control loops'),
                  ('spectra_kept', 'spectrum kept', 'spectra kept'),
                  ('law_calls', 'law call', 'law calls'),
                  ('pulses_fired', 'pulse fired', 'pulses fired'),
                  ('pulses_passed', 'pulse passed', 'pulses passed'),
                  ('plays', 'play', 'plays'),
                  ('playback_plays', 'playback play', 'playback plays'))

#: log kinds counted from the log, by the words a count takes
LOG_COUNTS = (('pulse', 'pulse logged', 'pulses logged'),
              ('play', 'play logged', 'plays logged'),
              ('intent', 'steering action', 'steering actions'),
              ('recording', 'recording entry', 'recording entries'))

#: the states a run is held in, as the services name them
HOLD_STATES = frozenset({'hold', 'held', 'paused', 'review', 'awaiting_review'})

#: log kinds that are a hold or a resume of their own
HOLD_KINDS = frozenset({'hold', 'held'})
RESUME_KINDS = frozenset({'resume', 'resumed'})

#: the senders a run log names that are no client: the service's own stops and
#: a sender the run was never told of (schema/PROTOCOL.md, "Run Log"; the
#: service's `session::SERVICE_SENDERS`)
SERVICE_SENDERS = frozenset({'the service (nobody held control)',
                             'the service (shutting down)',
                             'a sender the run was not told of',
                             'the service (an instrument limit)'})

#: the log kind of an agent client's own note (schema/PROTOCOL.md, "Agent
#: Notes"): the agent's record of its reasoning, never an operator's or the
#: controller's event
AGENT_NOTE = 'agent_note'

#: the log kind of a sequence runner's entry (schema/PROTOCOL.md, "Sequences"):
#: a step, an outcome or a hook, written by the service for the series; the
#: series' record, never an operator's action
SEQUENCE = 'sequence'

#: the `action` of the service's own notes on a run's control: the controller's
#: connection lost and control back (schema/PROTOCOL.md, "Session"). Their `by`
#: names the client the note is about, not a sender: never an operator's action.
#: So are the notes that a hand-off's scope ended with its run or its series and
#: the seat returned ("Agent Seat"): the service writes them, naming the agent.
SERVICE_NOTES = frozenset({
    'controller_lost', 'controller_back', 'run_scope_ended', 'series_scope_ended',
})


@dataclass(frozen=True)
class Event:
    """One entry of the run's log as a report reads it: when (seconds
    from the run's start, None when the record has no time for it), its
    kind and its words."""

    at_s: float | None
    kind: str
    text: str
    data: Mapping[str, Any] = field(default_factory=dict)

    def when(self) -> str:
        """'at 15.0 s', or that the record holds no time for the event."""
        return 'at a time not recorded' if self.at_s is None else f'at {self.at_s:.1f} s'


@dataclass(frozen=True)
class RunFacts:
    """What one run record says of its run, in a report's words.

    `levels` are the level changes as (seconds from the start, level in
    dB), `level_db` the level the run ended at (the end's own, else the
    last level change), None when the record holds none. `holds`,
    `resumes`, `alarms`, `trips`, `overloads` and `operator` are the
    log's entries of each sort. `counts` are (count, words) in the order
    printed. `outcome` is the end's code ('' for a run that did not end
    cleanly) and `outcome_text` it in words with the end's message, and
    that the emergency stop was issued when the end says so.
    """

    test: str
    run_id: str
    title: str
    source: str
    operator: str
    article: str
    specification: str
    notes: str
    start: str
    complete: bool
    outcome: str
    outcome_text: str
    level_db: float | None
    levels: tuple[tuple[float | None, float], ...] = ()
    fired: tuple[tuple[float | None, float], ...] = ()
    had_control: tuple[str, ...] = ()
    at_full_level_s: float | None = None
    holds: tuple[Event, ...] = ()
    resumes: tuple[Event, ...] = ()
    alarms: tuple[Event, ...] = ()
    trips: tuple[Event, ...] = ()
    overloads: tuple[Event, ...] = ()
    operator_actions: tuple[Event, ...] = ()
    agent_notes: tuple[Event, ...] = ()
    counts: tuple[tuple[int, str], ...] = ()
    events: tuple[Event, ...] = ()
    missing: tuple[str, ...] = ()

    @property
    def test_name(self) -> str:
        """The test in words, or the record's own word for one with no
        name here."""
        return TEST_NAMES.get(self.test, self.test or NOT_RECORDED)

    def levels_text(self) -> str:
        """'-3 dB at 15.0 s, 0 dB at 17.0 s', or that the record holds
        no level change."""
        return _levels(self.levels)

    def level_changes_text(self) -> str:
        """The same, or where the log has no level change of its own the level of each shot
        that was at another than the one before: a shock or a replication run changes between
        them, and may log no more of it."""
        return _levels(self.levels or self.fired)

    def ran_by(self) -> str:
        """The operator the setup names, else who had control by the run's log."""
        if self.operator != NOT_RECORDED or not self.had_control:
            return self.operator
        return f'{", ".join(self.had_control)}, who had control'

    def interruptions_text(self) -> str:
        """The holds, resumes and trips, in order, with their times."""
        found = sorted((*self.holds, *self.resumes, *self.trips),
                       key=lambda e: (e.at_s is None, e.at_s or 0.0))
        if not found:
            return 'none in the run record'
        return '; '.join(f'{_sort(e)} {e.when()}: {e.text}' for e in found)

    def counts_text(self) -> str:
        """'3 pulses, 2 levels', or that the record holds no counts."""
        if not self.counts:
            return 'no counts in the run record'
        return ', '.join(f'{n} {words}' for n, words in self.counts)

    def summary_line(self, name: str, together: Sequence[str] = ()) -> str:
        """One line under the chronology for the run of record `name`:
        its test and source, who, what and to which document, its levels,
        alarms and counts."""
        with_ = f' (with {", ".join(together)})' if together else ''
        alarms = ('; '.join(f'{e.when()}: {e.text}' for e in self.alarms)
                  if self.alarms else 'none')
        overloads = ('; '.join(f'{e.when()}: {e.text}' for e in self.overloads)
                     if self.overloads else 'none')
        return (f'{name}{with_}, from its run record: {TEST_TYPES.get(self.test, self.test_name)} run '
                f'{self.run_id or NOT_RECORDED}, {self.source}; operator '
                f'{self.ran_by()}; article {self.article}; specification '
                f'{self.specification}; levels {self.level_changes_text()}; alarms '
                f'{alarms}; overloads {overloads}; {self.counts_text()}; ended '
                f'{self.outcome_text.rstrip(".")}.')


def _levels(levels: Sequence[tuple[float | None, float]]) -> str:
    if not levels:
        return 'no level change in the run record'
    return ', '.join(f'{_db(level)} ' + ('at a time not recorded' if at is None
                                          else f'at {at:.1f} s')
                     for at, level in levels)


def _db(level: float) -> str:
    level = float(level) + 0.0
    return f'{level:+g} dB' if level else '0 dB'


def _sort(event: Event) -> str:
    if event.kind in RESUME_KINDS or event.kind == 'resume':
        return 'resumed'
    if event.kind == 'trip':
        return 'trip'
    return 'hold'


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _text(value: Any) -> str:
    text = str(value or '').strip()
    return text or NOT_RECORDED


def source_words(source: str | None) -> str:
    """'SIM (simulator)', 'HARDWARE', or that the record does not say:
    a label is never guessed."""
    if source == 'SIM':
        return 'SIM (simulator)'
    if source == 'HARDWARE':
        return 'HARDWARE'
    return 'source not stated in the run record'


def newest_first(records: Mapping[str, Any]) -> list[str]:
    """The names of run `records`, the one that started last first. Of two that started together, or
    that do not say when, the one later in the project comes first; one that does not say comes
    after every one that does."""
    def when(item: tuple[int, str]) -> tuple[bool, float, int]:
        start = records[item[1]].manifest.get('start')
        unix = _number(start.get('unix')) if isinstance(start, Mapping) else None
        return unix is not None, unix or 0.0, item[0]

    return [name for _k, name in sorted(enumerate(records), key=when, reverse=True)]


def start_text(manifest: Mapping[str, Any]) -> str:
    """The run's start with its UTC offset, ISO 8601, or ''."""
    start = manifest.get('start') or {}
    unix = _number(start.get('unix')) if isinstance(start, Mapping) else None
    if unix is None:
        return ''
    offset = _number(start.get('utc_offset_s')) or 0.0
    zone = _dt.timezone(_dt.timedelta(seconds=offset))
    return _dt.datetime.fromtimestamp(unix, zone).isoformat()


def _specification(manifest: Mapping[str, Any]) -> str:
    from hertzforge.io.seeds import SEEDED_FROM, standing_in

    spec = manifest.get('specification')
    seeded = standing_in(manifest.get('notes'))
    # the setup's own notes say which specification it was seeded from, and how it stood
    seeded = '' if seeded is None else f'{seeded.removeprefix(SEEDED_FROM).rstrip(".")}, by its setup'
    if not isinstance(spec, Mapping):
        return seeded or NOT_RECORDED
    document = str(spec.get('document') or '').strip()
    clause = str(spec.get('clause') or '').strip()
    if not document and not clause:
        return seeded or NOT_RECORDED
    said = ', '.join(part for part in (document or 'document not recorded',
                                       f'clause {clause}' if clause else '') if part)
    return f'{said}; {seeded}' if seeded else said


def lacked_text(found: RunFacts) -> str:
    """What the record lacked: the parts of it that are not there, and the facts nobody gave."""
    unnamed = [name for name in ('operator', 'article', 'specification')
               if getattr(found, name) == NOT_RECORDED]
    said = [*found.missing, *([f'{", ".join(unnamed)} not given'] if unnamed else [])]
    return '; '.join(said) or 'nothing'


def _end(record: Any) -> dict[str, Any]:
    end = (record.end or {}).get('end') if record.end else None
    return dict(end) if isinstance(end, Mapping) else {}


def ended_in_words(record: Any) -> str:
    """How a run ended, as its record says it: 'completed: Test complete.'"""
    end, outcome = _end(record), record.outcome
    if not outcome:
        return 'did not end cleanly: the run record holds no end'
    words = OUTCOMES.get(outcome, outcome.replace('_', ' '))
    message = str(end.get('message') or '').strip()
    left_out = end.get('left_out')  # what the end broke off, which gave no reading
    if isinstance(left_out, Mapping) and left_out.get('message'):
        message = f'{message} {left_out["message"]}'.strip()
    return (f'{words}: {message}' if message else words) + (
        '; the emergency stop was issued' if end.get('emergency_stop') is True else '')


def _plural(n: int, one: str, many: str) -> tuple[int, str]:
    return n, one if n == 1 else many


def log_events(record: Any) -> tuple[Event, ...]:
    """The entries of the run's log, in order, at the seconds from its start they were written."""
    start = record.manifest.get('start')
    origin = _number(start.get('unix')) if isinstance(start, Mapping) else None
    events = []
    for entry in record.log:
        at = _number(entry.get('at_unix'))
        data = entry.get('data') if isinstance(entry.get('data'), Mapping) else {}
        events.append(Event(None if at is None or origin is None else at - origin,
                            str(entry.get('kind', '') or ''),
                            str(entry.get('text', '') or ''), dict(data)))
    return tuple(events)


def facts(record: Any, events: Sequence[Event] | None = None) -> RunFacts:
    """What `record` (a `RunRecord`) says of its run.

    Parameters
    ----------
    record : RunRecord
        The run's record.
    events : sequence of Event, optional
        The entries of its log, where they are read at other times than
        `log_events` gives.

    Returns
    -------
    RunFacts
    """
    manifest = record.manifest
    events = log_events(record) if events is None else events
    levels: list[tuple[float | None, float]] = []
    fired: list[tuple[float | None, float]] = []
    holds: list[Event] = []
    resumes: list[Event] = []
    full_from: float | None = None
    full_s: float | None = None
    in_hold = False
    for event in events:
        if event.kind == 'level':
            level = _number(event.data.get('level_db'))
            if level is None:
                level = _number(event.data.get('to_db'))
            if level is not None:
                levels.append((event.at_s, level))
        elif event.kind in ('pulse', 'play'):
            level = _number(event.data.get('level_db', event.data.get('rung_db')))
            if level is not None and (not fired or fired[-1][1] != level):
                fired.append((event.at_s, level))
        elif event.kind in HOLD_KINDS:
            holds.append(event)
        elif event.kind in RESUME_KINDS:
            resumes.append(event)
        elif event.kind == 'state':
            to = str(event.data.get('to', '') or '')
            was = str(event.data.get('from', '') or '')
            if to in HOLD_STATES and not in_hold:
                holds.append(event)
                in_hold = True
            elif was in HOLD_STATES and in_hold:
                resumes.append(Event(event.at_s, 'resume', event.text, event.data))
                in_hold = False
            if to == 'full_level' and full_from is None:
                full_from = event.at_s
            elif was == 'full_level' and full_from is not None and full_s is None \
                    and event.at_s is not None:
                full_s = event.at_s - full_from
    end = _end(record)
    trips = [e for e in events if e.kind == 'trip']
    trip = end.get('trip')
    if isinstance(trip, Mapping) and not trips:
        words = str(trip.get('message') or trip.get('kind') or 'a trip')
        trips.append(Event(_number(end.get('at_s')), 'trip', words, dict(trip)))
    level_db = _number(end.get('level_db'))
    if level_db is None and levels:
        level_db = levels[-1][1]
    outcome = record.outcome
    outcome_text = ended_in_words(record)
    counts: list[tuple[int, str]] = []
    summary = (record.end or {}).get('summary') if record.end else None
    if isinstance(summary, Mapping):
        for key, one, many in SUMMARY_COUNTS:
            value = summary.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                counts.append(_plural(value, one, many))
    recordings = [name for name, stream in record.streams.items()
                  if stream.get('kind') == 'recording']
    if recordings or record.test == 'recorder':
        counts.append(_plural(len(recordings), 'recording', 'recordings'))
    passes = _sweep_passes(record)
    if passes is not None:
        counts.append(_plural(passes, 'sweep pass', 'sweep passes'))
    for kind, one, many in LOG_COUNTS:
        n = sum(1 for e in events if e.kind == kind)
        if n:
            counts.append(_plural(n, one, many))
    return RunFacts(
        test=record.test, run_id=record.run_id, title=record.title,
        source=source_words(record.source),
        operator=_text(manifest.get('operator')),
        article=_text(manifest.get('article')),
        specification=_specification(manifest),
        notes=_text(manifest.get('notes')), start=start_text(manifest),
        complete=record.complete, outcome=outcome, outcome_text=outcome_text,
        level_db=level_db, levels=tuple(levels), fired=tuple(fired),
        had_control=_had_control(events), at_full_level_s=full_s,
        holds=tuple(holds), resumes=tuple(resumes),
        alarms=tuple(e for e in events if e.kind == 'alarm'), trips=tuple(trips),
        overloads=tuple(e for e in events if e.kind == 'overload'),
        operator_actions=tuple(e for e in events if _client_sent(e)),
        agent_notes=tuple(e for e in events if e.kind == AGENT_NOTE),
        counts=tuple(counts), events=tuple(events), missing=tuple(record.missing))


def _had_control(events: Sequence[Event]) -> tuple[str, ...]:
    """Who had control of the run, by its log."""
    return tuple(dict.fromkeys(
        str(e.data.get('by')).removesuffix(' (controller)') for e in events
        if _client_sent(e) and str(e.data.get('by')).endswith(' (controller)')))


def _client_sent(event: Event) -> bool:
    """Whether a client sent the entry: one naming its sender, or of the kind
    `operator`, unless the sender is the schedule or the service itself. An
    agent client's own note is no action: it records what the agent thought; nor
    is a sequence runner's entry: it records the series' steps; nor is the
    service's note that the controller was lost or is back, whose `by` names the
    client it is about."""
    if event.kind in (AGENT_NOTE, SEQUENCE):
        return False
    if event.data.get('action') in SERVICE_NOTES:
        return False
    by = event.data.get('by')
    if by == 'schedule' or by in SERVICE_SENDERS:
        return False
    return event.kind == 'operator' or by not in (None, '')


def _sweep_passes(record: Any) -> int | None:
    """The one-way sweeps a Sine run's levels hold (the distinct `pass`
    values its records filled), None when the record has no levels."""
    held = record.arrays.get('channel_levels', {})
    passes = held.get('pass')
    if passes is None:
        return None
    values = np.asarray(passes, dtype=float).ravel()
    values = values[np.isfinite(values)]
    return len(np.unique(values))


# ---- finding a history's record ------------------------------------------

def records(objects: Mapping[str, Any]) -> list[str]:
    """The run records in the project, by name, in its order."""
    from ..core.run_record import RunRecord

    return [name for name, obj in objects.items() if isinstance(obj, RunRecord)]


def record_of(objects: Mapping[str, Any], name: str,
              object_groups: Sequence[Mapping[str, Any]] | None = None) -> Any:
    """The run record the object `name` belongs to: the one run record in
    an object group that holds `name`. None when no group links it to
    exactly one, so data with no run record is read as before."""
    from ..core.run_record import RunRecord

    if object_groups is None:
        object_groups = getattr(objects, 'object_groups', None) or []
    for group in object_groups:
        members = list(group.get('members', ()))
        if name not in members:
            continue
        found = [objects[m] for m in members
                 if m in objects and isinstance(objects[m], RunRecord)]
        if len(found) == 1:
            return found[0]
    return None


def stream(name: str) -> str:
    """The result of a run an object was converted from: its name without the number a project
    gives it where an earlier run's has the name."""
    return re.sub(r' \(\d+\)$', '', name)


def full_level_records(objects: Mapping[str, Any], name: str,
                       object_groups: Sequence[Mapping[str, Any]] | None = None,
                       last: bool = False) -> list[int] | None:
    """The records of the spectrum `name` a report compares with its
    specification: the ones its run kept at full level, before the
    controlled stop ramped down (`run_convert.FULL_LEVEL`). A Random run
    also keeps a spectrum before each level change and one at its end;
    the first is a step below full level and the last is taken after the
    ramp down; a Mixed run keeps its spectra the same way. None when the
    object has no run record, or its run kept no full-level spectrum (a
    run written before it was kept, or one that stopped before full
    level): it is then read as before. A MIMO Random run keeps the
    spectra of each loop with its level, and with `last` the last at
    full level is read, which is the one its end judges."""
    from ..io.run_convert import full_level_label, record_label
    from .run_figures import last_loop

    measured = objects.get(name)
    blocks = getattr(measured, 'block', None)
    record = record_of(objects, name, object_groups) if blocks is not None else None
    if record is None:
        return None
    lines = (record.results.get(stream(name)) or {}).get('records')
    label = full_level_label(lines)
    if last and label is None and record.test == 'mimo_random' and lines:
        at = last_loop(lines)
        if at is not None and lines[at]['level_db'] == 0.0:
            label = record_label(lines[at], at)
    rows = [i for i, block in enumerate(blocks) if block == label]
    return rows or None


# ---- the live references a report's text makes to a record ---------------

def _array(record: Any, result: str, name: str) -> np.ndarray | None:
    held = record.arrays.get(result, {})
    return None if name not in held else np.asarray(held[name])


def _unit(record: Any, result: str, name: str) -> str:
    for array in record.results.get(result, {}).get('arrays', ()) or ():
        if array.get('name') == name:
            return str(array.get('unit', '') or '')
    return ''


def _lines(record: Any, result: str, count: int) -> np.ndarray | None:
    """The frequencies of a result's lines from its abscissa's start and
    step, None when its description gives neither."""
    abscissa = record.results.get(result, {}).get('abscissa') or {}
    start, step = _number(abscissa.get('start')), _number(abscissa.get('step'))
    if start is None or step is None:
        return None
    return start + step * np.arange(count)


def _with_unit(value: float, unit: str) -> str:
    return f'{value:.4g} {unit}'.rstrip() if unit else f'{value:.4g}'


def condition_text(record: Any) -> str:
    """The identification's condition number (dimensionless): its
    largest over the band and the line it falls on, its smallest, and
    the gate's limit and verdict as the end's report gives them."""
    condition = _array(record, 'identification', 'condition')
    if condition is None or condition.size == 0:
        return f'the condition number is {NOT_RECORDED}'
    values = condition.astype(float).ravel()
    finite = np.isfinite(values)
    if not finite.any():
        return 'the condition number recorded holds no finite value'
    worst = int(np.nanargmax(np.where(finite, values, -np.inf)))
    lines = _lines(record, 'identification', values.size)
    at = '' if lines is None else f' at {lines[worst]:g} Hz'
    text = (f'the condition number (dimensionless) of the identified transfer '
            f'function over {values.size} line{"s" * (values.size != 1)} runs from '
            f'{low_to_high(np.nanmin(values[finite]), values[worst]):.4g}{at}')
    gates = ((record.end or {}).get('report') or {}).get('gates') if record.end else None
    if isinstance(gates, Mapping) and _number(gates.get('condition_limit')) is not None:
        verdict = gates.get('passed')
        text += (f'; the gate allowed at most {gates["condition_limit"]:g}, and '
                 + ('passed' if verdict is True else 'failed' if verdict is False
                    else 'its verdict is not recorded'))
    return text


def _drive_labels(record: Any, count: int) -> list[str]:
    drives = (record.resolved.get('channels') or {}).get('drives') or []
    labels = [str(d.get('label') or f'drive {d.get("channel")}') for d in drives
              if isinstance(d, Mapping)]
    return labels if len(labels) == count else [f'drive {k + 1}' for k in range(count)]


def drive_prediction_text(record: Any) -> str:
    """The drives the control law's seed asked for before the loop
    engaged, the drive prediction: each drive's rms from its spectral
    density on the band's lines (V rms from V^2/Hz), against its ceiling
    where the setup gives one."""
    drive = _array(record, 'law_calls', 'drive')
    calls = record.results.get('law_calls', {}).get('records') or []
    seeds = [k for k, line in enumerate(calls)
             if isinstance(line, Mapping) and line.get('call') == 'seed']
    abscissa = record.results.get('law_calls', {}).get('abscissa') or {}
    step = _number(abscissa.get('step'))
    if drive is None or not seeds or drive.ndim != 3 or step is None:
        return f'the drive prediction is {NOT_RECORDED}'
    unit = _unit(record, 'law_calls', 'drive')
    if unit != 'V^2/Hz':
        return (f'the drive prediction is recorded in {unit or "no unit"}, not V^2/Hz, so '
                'its rms is not read')
    # each line's matrix is packed by its upper triangle, row by row,
    # down the first axis; the lines run along the second
    seed = drive[seeds[0]]
    size = seed.shape[0]
    count = round((math.sqrt(8 * size + 1) - 1) / 2)
    if count * (count + 1) // 2 != size:
        return ('the drive prediction is packed in a form this report does not read, '
                'so its rms is not given')
    rows, cols = np.triu_indices(count)
    diagonal = np.real(seed[rows == cols])
    rms = np.sqrt(np.sum(diagonal, axis=1) * step)
    drives = (record.resolved.get('channels') or {}).get('drives') or []
    ceilings = [_number(d.get('ceiling_vrms')) for d in drives if isinstance(d, Mapping)]
    labels = _drive_labels(record, count)
    parts = []
    for k, value in enumerate(rms):
        part = f'{labels[k]} {value:.4g} V rms'
        if len(ceilings) == count and ceilings[k] is not None:
            part += f' (ceiling {ceilings[k]:g} V rms)'
        parts.append(part)
    return ('the control law\'s seed, before the loop engaged, asked for '
            + ', '.join(parts))


def drive_rms_text(record: Any) -> str:
    """Each drive's rms over the run as the end's report gives it, and
    the smallest cap the guards set on it."""
    report = (record.end or {}).get('report') if record.end else None
    values = report.get('drive_rms_v') if isinstance(report, Mapping) else None
    if not isinstance(values, list) or not values:
        return f'the drives\' rms is {NOT_RECORDED}'
    labels = _drive_labels(record, len(values))
    caps = report.get('min_cap') if isinstance(report.get('min_cap'), list) else []
    parts = []
    for k, value in enumerate(values):
        if _number(value) is None:
            parts.append(f'{labels[k]} not recorded')
            continue
        part = f'{labels[k]} {value:.4g} V rms'
        if len(caps) == len(values) and _number(caps[k]) is not None:
            part += f' (smallest cap {caps[k]:g})'
        parts.append(part)
    return 'over the run the drives played ' + ', '.join(parts)


def control_error_text(record: Any) -> str:
    """Each controlled quantity's rms against its reference and the
    error in dB, as the end's report gives them."""
    report = (record.end or {}).get('report') if record.end else None
    if not isinstance(report, Mapping):
        return f'the control error is {NOT_RECORDED}'
    measured, wanted = report.get('control_rms'), report.get('reference_rms')
    errors = report.get('control_error_db')
    if not all(isinstance(v, list) for v in (measured, wanted, errors)) \
            or not len(measured) == len(wanted) == len(errors):
        return f'the control error is {NOT_RECORDED}'
    unit = ''
    controls = (record.resolved.get('channels') or {}).get('controls') or []
    units = {str(c.get('unit') or '') for c in controls if isinstance(c, Mapping)}
    if len(units) == 1:
        unit = f' {units.pop()} rms'
    labels = [str(c.get('label') or f'control {k + 1}') for k, c in enumerate(controls)
              if isinstance(c, Mapping)]
    if len(labels) != len(errors):
        labels = [f'control {k + 1}' for k in range(len(errors))]
    return 'at the end ' + ', '.join(
        f'{labels[k]} {measured[k]:.4g}{unit} against its reference '
        f'{wanted[k]:.4g}{unit}, {errors[k]:+.2f} dB'
        for k in range(len(errors)))


def control_levels_text(record: Any) -> str:
    """Each controlled quantity's rms against its reference's, as the
    end's report gives them, and the one over the other in dB. The end's
    own `control_error_db` is another reading, the rms over the lines of
    the error at each, and is not said beside two levels it is not the
    ratio of."""
    report = (record.end or {}).get('report') if record.end else None
    if not isinstance(report, Mapping):
        return f'the control error is {NOT_RECORDED}'
    measured, wanted = report.get('control_rms'), report.get('reference_rms')
    if not all(isinstance(v, list) and all(_number(each) for each in v)
               for v in (measured, wanted)) or len(measured) != len(wanted):
        return f'the control error is {NOT_RECORDED}'
    unit = ''
    controls = (record.resolved.get('channels') or {}).get('controls') or []
    units = {str(c.get('unit') or '') for c in controls if isinstance(c, Mapping)}
    if len(units) == 1:
        unit = f' {units.pop()} rms'
    labels = [str(c.get('label') or f'control {k + 1}') for k, c in enumerate(controls)
              if isinstance(c, Mapping)]
    if len(labels) != len(measured):
        labels = [f'control {k + 1}' for k in range(len(measured))]
    return 'at the end, the rms over the band, ' + '; '.join(
        f'{labels[k]} {measured[k]:.4g}{unit} against its reference '
        f'{wanted[k]:.4g}{unit}, {20.0 * math.log10(measured[k] / wanted[k]):+.2f} dB'
        for k in range(len(measured)))


def _last_at_level(level: np.ndarray | None, time: np.ndarray | None,
                   *arrays: np.ndarray | None) -> tuple[float, float, tuple[float, ...]] | None:
    """The last point at the highest level the series reached where every
    array holds a finite value: (time, level, values). None when there
    is no such point or an array is missing."""
    if level is None or time is None or any(a is None for a in arrays):
        return None
    flats = [np.asarray(a, dtype=float).ravel() for a in (level, time, *arrays)]
    if len({f.size for f in flats}) != 1:
        return None
    held = np.logical_and.reduce([np.isfinite(f) for f in flats])
    if not held.any():
        return None
    top = np.max(flats[0][held])
    at = np.flatnonzero(held & (flats[0] == top))
    k = int(at[-1])
    return float(flats[1][k]), float(flats[0][k]), tuple(float(f[k]) for f in flats[2:])


def mixed_parts_text(record: Any) -> str:
    """Each part of a Mixed Mode run at its last recorded point at the
    highest level the run reached: each tone's and narrowband's
    frequency, measured level and reference, and the controller's error,
    and the floor's, with their units and the time of the point."""
    parts = []
    for result, what in (('tone_levels', 'tone'), ('band_levels', 'narrowband'),
                         ('floor_levels', 'floor')):
        level = _array(record, result, 'level_db')
        time = _array(record, result, 'time')
        target = _array(record, result, 'target')
        if level is None or target is None:
            continue
        unit = _unit(record, result, 'target')
        names = ('measured', 'target', 'error_db')
        if target.ndim == 3:
            series = [(f'{what} {k + 1}',
                       [_array(record, result, n)[:, k] for n in (*names, 'frequency')])
                      for k in range(target.shape[1])]
        else:
            series = [(f'the {what}', [_array(record, result, n) for n in names])]
        for label, arrays in series:
            point = _last_at_level(level, time, *arrays)
            if point is None:
                parts.append(f'{label}: no point recorded')
                continue
            at_s, at_db, values = point
            m, t, e = values[:3]
            where = f' at {values[3]:g} Hz' if len(values) > 3 else ''
            rms = ' rms' if what == 'floor' else ''
            parts.append(f'{label}{where}: {_with_unit(m, unit)}{rms} measured, '
                         f'{_with_unit(t, unit)}{rms} its reference, error {e:+.2f} dB '
                         f'(at {at_s:g} s from engage, {_db(at_db)})')
    if not parts:
        return f'the parts\' levels are {NOT_RECORDED}'
    return ('at the last point recorded at the highest level reached, as the controller '
            'measured it: ' + '; '.join(parts))


def _judged_name(judged: Mapping[str, Any]) -> str:
    label, index = judged.get('label'), judged.get('index')
    role = str(judged.get('role') or 'channel')
    if label and index is not None:
        return f'{label} on {role} channel {index}'
    if label:
        return str(label)
    return f'{role} channel {index}' if index is not None else role


def _judged_text(judged: Mapping[str, Any]) -> str:
    """One judged channel or part in words: how many of its lines,
    points, pulses or plays were within the tolerance, the tolerance, and
    the worst."""
    count, within = _number(judged.get('judged')), _number(judged.get('within'))
    if count is None or within is None:
        return f'{_judged_name(judged)}: {NOT_RECORDED}'
    basis = str(judged.get('basis') or 'items')
    words = f'{_judged_name(judged)}: {within:g} of {count:g} {basis} within'
    band = judged.get('tolerance_db')
    if judged.get('role') == 'limit':
        words += ' its ceiling'
    elif isinstance(band, list) and len(band) == 2 and all(
            _number(b) is not None for b in band):
        words += f' {_number(band[0]):+g}/{_number(band[1]):+g} dB'
    elif isinstance(judged.get('tolerance'), Mapping) and (
            gate := _number(judged['tolerance'].get('gate_rms_error_pct'))) is not None:
        words += f' the {gate:g}% rms gate'
    else:
        words += ' its tolerance'
    worst = judged.get('worst')
    first = worst[0] if isinstance(worst, list) and worst else None
    if isinstance(first, Mapping):
        hz, error = _number(first.get('hz')), _number(first.get('error_db'))
        if hz is not None and error is not None:
            words += f', worst {error:+.2f} dB at {hz:g} Hz'
        else:
            which = next((f'{k} {first[k]}' for k in ('pulse', 'play') if k in first), '')
            how = next((f'{_number(first[k]):g}{unit}' for k, unit in
                        (('rms_error_pct', '% rms error'), ('error_pct', '% error'),
                         ('error_db', ' dB error'),
                         ('global_srs_error_db', ' dB global error'),
                         ('worst_error_db', ' dB error at its worst band'))
                        if _number(first.get(k)) is not None), '')
            band = _number(first.get('worst_band_hz'))
            if how and band is not None:
                how += f' ({band:g} Hz)'
            if which or how:
                words += ', worst ' + ' with '.join(w for w in (which, how) if w)
    return words


def outcome_summary_text(record: Any) -> str:
    """The run's outcome summary (`end.json` `outcome`) in words: what
    was met against the setup's tolerances on each control and limit
    channel or part, the worst of each, the time at full level, and what
    it was judged on."""
    summary = getattr(record, 'outcome_summary', None)
    if not isinstance(summary, Mapping):
        return f'the outcome summary is {NOT_RECORDED}'
    if summary.get('error'):
        return f'the outcome summary could not be made: {summary["error"]}'
    judged = [j for j in summary.get('judged') or [] if isinstance(j, Mapping)]
    words = '; '.join(_judged_text(j) for j in judged)
    on = summary.get('judged_on')
    if not judged:
        # A module with nothing to judge says why in `judged_on` itself.
        words = str(on) if on else 'nothing was judged against a tolerance'
        if words.startswith('every '):
            # what a module would judge, which reads as what the run did
            words = f'nothing was judged: the test judges {words}, and the run has none'
    elif on:
        words += f' (judged on {on})'
    detail = summary.get('detail')
    settling = _number(detail.get('settling_points')) if isinstance(detail, Mapping) else None
    if settling:
        words += (f'; {settling:g} point{"s" * (settling != 1)} in the controller\'s settle '
                  'window, not judged')
    earlier = detail.get('earlier_plays') if isinstance(detail, Mapping) else None
    if isinstance(earlier, Mapping) and (plays := _number(earlier.get('plays'))):
        within = _number(earlier.get('within'))
        words += (f'; {plays:g} earlier play{"s" * (plays != 1)} at full level, not judged'
                  + (f' ({within:g} within the gate)' if within is not None else ''))
    held = _number(summary.get('full_level_s'))
    if held is not None:
        words += f'; {held:g} s at full level'
    return words


def survey_text(record: Any) -> str:
    """An Explorer run's survey: each frequency the tone visited with
    the control row's amplitude there, peak, and the highest point."""
    frequency = _array(record, 'survey', 'frequency')
    level = _array(record, 'survey', 'level')
    if frequency is None or level is None or frequency.size == 0:
        return f'the survey is {NOT_RECORDED}'
    unit = _unit(record, 'survey', 'level')
    points = '; '.join(f'{f:g} Hz {_with_unit(v, unit)} peak'
                       for f, v in zip(frequency.ravel(), level.ravel(), strict=True))
    worst = int(np.nanargmax(level.ravel()))
    return (f'{frequency.size} point{"s" * (frequency.size != 1)} ({points}); the highest '
            f'{_with_unit(float(level.ravel()[worst]), unit)} peak at '
            f'{float(frequency.ravel()[worst]):g} Hz')


def measured_text(record: Any) -> str:
    """What an Explorer run measured at its end, as its end gives it:
    each acquired channel's rms, the measured frequency, the control
    row's motion and the survey's peak, with their units."""
    measured = (record.end or {}).get('measured') if record.end else None
    if not isinstance(measured, Mapping) or not measured:
        return f'what the run measured at its end is {NOT_RECORDED}'
    parts = []
    for channel in measured.get('channels') or ():
        if isinstance(channel, Mapping) and _number(channel.get('rms')) is not None:
            parts.append(f'channel {channel.get("index")} {channel["rms"]:.4g} '
                         f'{channel.get("unit", "")} rms'.rstrip())
    hz = _number(measured.get('measured_hz'))
    parts.append(f'measured frequency {hz:g} Hz' if hz is not None
                 else 'measured frequency not recorded')
    control = measured.get('control')
    if isinstance(control, Mapping):
        for key, words, unit in (('velocity_ips', 'velocity', 'in/s'),
                                 ('displacement_mil', 'displacement', 'mil')):
            value = _number(control.get(key))
            if value is not None:
                parts.append(f'control row {words} {value:.4g} {unit}')
    peak = measured.get('peak')
    if isinstance(peak, Mapping) and _number(peak.get('hz')) is not None:
        level = _number(peak.get('level'))
        parts.append(f'survey peak at {peak["hz"]:g} Hz'
                     + (f', {level:.4g}' if level is not None else ''))
    return 'at its end, as the run wrote it: ' + '; '.join(parts)


def recordings_text(record: Any) -> str:
    """A Recorder run's recordings: each one's name, trigger, length and
    pre-window, gaps and fault."""
    found = []
    for name, stream in record.streams.items():
        if stream.get('kind') != 'recording':
            continue
        rate = _number(stream.get('fs_hz'))
        frames = stream.get('frames')
        length = (f'{frames} frames' + (f', {frames / rate:g} s' if rate else '')
                  if isinstance(frames, int) else 'length not recorded')
        gaps = stream.get('gaps') or []
        fault = stream.get('fault')
        found.append(f'{name}: trigger {stream.get("trigger") or NOT_RECORDED}, {length}, '
                     f'{stream.get("pre_frames", 0)} frames before its trigger, '
                     f'{len(gaps)} gap{"s" * (len(gaps) != 1)}'
                     + (f', fault: {fault}' if fault else ''))
    if not found:
        return 'the run made no recording'
    return '; '.join(found)


def row_statistics_text(record: Any) -> str:
    """Each recorded row's statistics over a Recorder run, as its end
    gives them, in the row's unit."""
    rows = (record.end or {}).get('rows') if record.end else None
    if not isinstance(rows, list) or not rows:
        return f'the rows\' statistics are {NOT_RECORDED}'
    units = {int(r['index']): str(r.get('units', '') or '')
             for r in record.table.get('rows', ()) if isinstance(r, Mapping)
             and isinstance(r.get('index'), int)}
    parts = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        unit = units.get(row.get('index'), '')
        parts.append(f'row {row.get("index")}: mean {row.get("mean", 0):g} {unit}, rms '
                     f'{row.get("rms", 0):g} {unit}, peak {row.get("peak", 0):g} {unit}, '
                     f'crest {row.get("crest", 0):g}, kurtosis {row.get("kurtosis", 0):g}'
                     .replace('  ', ' '))
    return '; '.join(parts)


def events_text(found: Sequence[Event]) -> str:
    """The events in order, each with its time, or 'none'."""
    if not found:
        return 'none'
    return '; '.join(f'{e.when()}: {e.text}' for e in found)


#: every live reference a report may make to a run record, by field
#: a report holds these names and reads them again each time it is drawn, so one issued keeps its
#: words only while each goes on reading as it did: a better reading is another name
FIELDS = {
    'test_type': lambda r, f: TEST_TYPES.get(f.test, f.test_name),
    'ran_by': lambda r, f: f.ran_by(),
    'level_changes': lambda r, f: f.level_changes_text(),
    'control_levels': lambda r, f: control_levels_text(r),
    'test': lambda r, f: f.test_name,
    'run_id': lambda r, f: f.run_id or NOT_RECORDED,
    'title': lambda r, f: f.title or NOT_RECORDED,
    'source': lambda r, f: f.source,
    'operator': lambda r, f: f.operator,
    'article': lambda r, f: f.article,
    'specification': lambda r, f: f.specification,
    'notes': lambda r, f: f.notes,
    'start': lambda r, f: f.start.replace('T', ' ') or NOT_RECORDED,
    'outcome': lambda r, f: f.outcome_text.rstrip('.'),
    'met': lambda r, f: outcome_summary_text(r),
    'level': lambda r, f: NOT_RECORDED if f.level_db is None else _db(f.level_db),
    'levels': lambda r, f: f.levels_text(),
    'interruptions': lambda r, f: f.interruptions_text(),
    'alarms': lambda r, f: events_text(f.alarms),
    'trips': lambda r, f: events_text(f.trips),
    'overloads': lambda r, f: events_text(f.overloads),
    'operator_actions': lambda r, f: events_text(f.operator_actions),
    'counts': lambda r, f: f.counts_text(),
    'missing': lambda r, f: lacked_text(f),
    'condition': lambda r, f: condition_text(r),
    'drive_prediction': lambda r, f: drive_prediction_text(r),
    'drive_rms': lambda r, f: drive_rms_text(r),
    'control_error': lambda r, f: control_error_text(r),
    'parts': lambda r, f: mixed_parts_text(r),
    'survey': lambda r, f: survey_text(r),
    'measured': lambda r, f: measured_text(r),
    'steering': lambda r, f: events_text([e for e in f.events if e.kind == 'intent']),
    'recordings': lambda r, f: recordings_text(r),
    'row_statistics': lambda r, f: row_statistics_text(r),
    'station_calibration': lambda r, f: _station_calibration(r),
    'ladder': lambda r, f: _ladder(r),
    'pulses': lambda r, f: events_text([e for e in f.events if e.kind == 'pulse']),
    'plays': lambda r, f: events_text([e for e in f.events if e.kind == 'play']),
    'own_verdict': lambda r, f: _own(r, 'verdict_text'),
    'level_reached': lambda r, f: _own(r, 'level_reached_text'),
    'schedule': lambda r, f: _own(r, 'schedule_text'),
    # the record's own, else what the project's details say, said to be the project's
    'known_operator': lambda r, f: _known(f, 'operator') or _anew(r, 'run_operator'),
    'known_article': lambda r, f: _known(f, 'article') or f.article,
    **{field: lambda r, f, field=field: _anew(r, field) for field in (
        'run_levels', 'run_interruptions', 'run_alarms', 'run_overloads', 'run_counts', 'run_met',
        'run_pulses', 'run_steering', 'run_operator', 'run_start', 'run_level_times',
        'run_full_level', 'run_judgment', 'run_verdict', 'run_standing', 'run_highpass',
        'run_parts', 'run_alarm_list', 'run_pulse_required')},
}


def _known(found: RunFacts, field: str) -> str:
    """The project's word for a fact the run's record does not hold (`core.project_details`), ''
    where the record holds it or the project says nothing."""
    return project_details.instead(field) if getattr(found, field) == NOT_RECORDED else ''


def with_the_projects(found: RunFacts) -> RunFacts:
    """The facts of a run with the article and the operator the project being read gives, where the
    record holds none."""
    known = {field: _known(found, field) for field in ('operator', 'article')}
    return replace(found, **{field: said for field, said in known.items() if said})


def _anew(record: Any, field: str) -> str:
    from .run_readings import FIELDS as readings

    return readings[field](record)


def _own(record: Any, reader: str) -> str:
    from . import own_record

    return getattr(own_record, reader)(record)


def _ladder(record: Any) -> str:
    from .run_figures import ladder_text

    return ladder_text(record)


def _station_calibration(record: Any) -> str:
    from ..core.station_record import run_words

    return run_words(record.station_calibration)


def field_value(record: Any, name: str) -> str | None:
    """The live reference `name` of a run record, in words; None for a
    field a run record does not answer, which the page leaves as
    written."""
    reader = FIELDS.get(name)
    return None if reader is None else reader(record, facts(record))
