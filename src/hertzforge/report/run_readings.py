"""A run record as a new report reads it, where the first readings (`run_records.FIELDS`) fell short:
every alarm wherever a module keeps it, the level a run started at, one clock, and words for the
control service's names of its own files.

A report holds the names of the fields it reads, and one made before goes on reading as it did, so
each of these has a name of its own, starting `run_`."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from itertools import pairwise
from types import SimpleNamespace
from typing import Any

import numpy as np

from .run_records import (
    Event,
    RunFacts,
    _array,
    _number,
    _plural,
    events_text,
    facts,
    log_events,
    outcome_summary_text,
)

#: what a play of a MIMO TWR run is watched for, as its log names it; another kind reads as written
WATCHED = {'envelope': 'its envelope', 'unseen_share': 'the share of the drive no control sees',
           'unseen_peak': 'the peak of the drive no control sees', 'limit_peak': 'its peak limit',
           'limit_rms': 'its rms limit', 'drive_vpk': 'its drive limit'}


def channel_name(record: Any, index: Any) -> str:
    """A channel by what the run's channel table calls it, else by its number."""
    row = next((each for each in record.table.get('rows') or () if isinstance(each, Mapping)
                and str(each.get('index')) == str(index)), {})
    return str(row.get('description') or '').strip() or f'channel {index}'


# ---- one clock ---------------------------------------------------------------------

def _on_station_clock(record: Any, events: Sequence[Event]) -> tuple[Event, ...]:
    """The events at the seconds of the run they came at, by the station's frames, as the service's
    screen and the record's end count them. The time they were written at is another where the
    simulator runs faster than the clock. An entry with no frame is at the one before it; the events
    are as they were where the record gives no frames, or frames that start over."""
    rate = _number((record.manifest.get('grid') or {}).get('fs_hz'))
    first = _number((record.manifest.get('start') or {}).get('station_frame')) or 0.0
    frames, last = [], first
    for entry in record.log:
        frame = _number(entry.get('frame'))
        last = last if frame is None else frame
        frames.append(last)
    if not rate or not any(frames) or any(b < a for a, b in pairwise(frames)):
        return tuple(events)
    return tuple(replace(event, at_s=(frame - first) / rate)
                 for event, frame in zip(events, frames, strict=True))


# ---- the alarms --------------------------------------------------------------------

def _of_a_play(record: Any, event: Event) -> list[Event]:
    """The alarms and the abort a play's own entry holds, which its log says nowhere else."""
    def said(crossed: Mapping[str, Any], what: str) -> Event:
        kind, channel = str(crossed.get('kind') or ''), crossed.get('channel')
        value, bound = _number(crossed.get('value')), _number(crossed.get('bound'))
        level = _number(event.data.get('rung_db', event.data.get('level_db')))
        where = f'play {event.data.get("play")}' + ('' if level is None else f' at {level:g} dB')
        who = '' if channel in (None, '') else f'{channel_name(record, channel)} '
        numbers = '' if None in (value, bound) else f', {value:.4g} against a bound of {bound:.4g}'
        return Event(event.at_s, what, f'in {where}, {who}went past the {what} bound of '
                     f'{WATCHED.get(kind, kind.replace("_", " "))}{numbers}', dict(crossed))

    found = [said(each, 'alarm') for each in event.data.get('alarms') or ()
             if isinstance(each, Mapping)]
    trip = event.data.get('trip')
    return found + ([said(trip, 'abort')] if isinstance(trip, Mapping) else [])


def _of_a_pulse(event: Event) -> list[Event]:
    """What a shock pulse's own entry holds of its bands outside, for a pulse with no alarm entry."""
    level = _number(event.data.get('level_db'))
    number = _number(event.data.get('pulse'))
    return [Event(event.at_s, what, f'pulse {"" if number is None else f"{number + 1:g} "}'
                  f'{"" if level is None else f"at {level:g} dB "}had {count:g} '
                  f'band{"s" * (count != 1)} outside the {what} band')
            for what in ('alarm', 'abort')
            if (count := _number(event.data.get(f'{what}_bands')))]


def _of_the_parts(record: Any, engaged: float | None) -> list[Event]:
    """The alarms of a single-shaker Mixed Mode run, which logs none: it keeps them reading by
    reading beside each part's level."""
    found = []
    for result in ('floor_levels', 'tone_levels', 'band_levels'):
        time, alarm, error = (_array(record, result, key) for key in ('time', 'alarm', 'error_db'))
        if time is None or alarm is None or error is None or alarm.shape != error.shape:
            continue
        names = (record.results.get(result) or {}).get('parts') or ()
        # a block of readings a record, the parts between
        alarm, error = (np.moveaxis(each.reshape(len(time), -1, time.shape[1]), 1, 0).reshape(
            -1, time.size) for each in (alarm, error))
        for k, (raised, off) in enumerate(zip(alarm, error, strict=True)):
            at = np.flatnonzero(raised == 1)
            if not at.size:
                continue
            when = time.ravel()[at]
            name = names[k] if k < len(names) else f'part {k + 1}'
            held = off[at][np.isfinite(off[at])]
            worst = f', worst {held[np.argmax(np.abs(held))]:+.2f} dB' if held.size else ''
            found.append(Event(
                None if engaged is None else engaged + float(when[0]), 'alarm',
                f'{name} outside its alarm band in {at.size} reading{"s" * (at.size != 1)}, from '
                f'{when[0]:.1f} to {when[-1]:.1f} s after the engage{worst}'))
    return found


def _alarms(record: Any, events: Sequence[Event]) -> tuple[Event, ...]:
    """Every alarm of the run, in order: the log's own entries, those kept inside its plays and
    pulses, and those kept beside the levels of a Mixed Mode run."""
    found: list[Event] = []
    logged = False      # an alarm entry since the pulse before
    for event in events:
        if event.kind == 'alarm':
            found.append(event)
            logged = True
        elif event.kind == 'play':
            found += _of_a_play(record, event)
        elif event.kind == 'pulse':
            found += [each for each in _of_a_pulse(event) if each.kind == 'abort' or not logged]
            logged = False
    if record.test == 'mixed':
        found += _of_the_parts(record, _reached(events, 'engaged'))
    return tuple(sorted(found, key=lambda e: (e.at_s is None, e.at_s or 0.0)))


# ---- the run -----------------------------------------------------------------------

def _reached(events: Sequence[Event], state: str) -> float | None:
    return next((e.at_s for e in events if e.kind == 'state' and e.data.get('to') == state), None)


def _levels(record: Any, found: RunFacts) -> tuple[tuple[float | None, float], ...]:
    """The levels the run played at with the one it started at, which a MIMO Random and a shock run
    log only as what the first change was from, or not at all where there was no change."""
    levels = found.levels or found.fired
    first = next((_number(e.data.get('from_db')) for e in found.events if e.kind == 'level'), None)
    at = found.fired[0][0] if found.fired else _reached(found.events, 'engaged')
    if first is None and not levels and at is not None:
        planned = (record.resolved.get('schedule') or {}).get('levels')
        first = (_number(planned[0].get('db')) if isinstance(planned, list) and planned
                 and isinstance(planned[0], Mapping) else None)
    return levels if first is None else ((at, first), *levels)


def _dwells(record: Any) -> bool:
    test = (record.setup.get('config') or {}).get('test')
    return isinstance(test, Mapping) and 'dwell' in str(test.get('kind') or '')


def read(record: Any) -> RunFacts:
    """What `record` says of its run: `run_records.facts`, by the station's clock, with every alarm
    and the level it started at, and a dwell not counted as a sweep."""
    events = _on_station_clock(record, log_events(record))
    found = facts(record, events)
    counts = found.counts
    if _dwells(record):
        counts = tuple(_plural(n, 'dwell', 'dwells') if words.startswith('sweep pass') else (n, words)
                       for n, words in counts)
    return replace(found, levels=_levels(record, found), counts=counts,
                   alarms=_alarms(record, events))


# ---- the service's words -----------------------------------------------------------

#: the control service's names of its own files, and what a reader is told for each
_FILE_WORDS = (
    (re.compile(r' \(results \w+\)'), ''),
    (re.compile(r'; the plays at full level before it in detail earlier_plays'), ''),
    (re.compile(r'by the core\'s verdict'), 'by the controller\'s verdict'),
    (re.compile(r' of control_sdm\b'), ''),
    (re.compile(r', record \d+ of \w+'), ''),
    (re.compile(r'\bon record \d+ of control_spectra \((\w+)\)'),
     lambda held: f'on the spectra kept for {held[1].replace("_", " ")}'),
)


def service_words(text: Any) -> str:
    """What the service says a run was judged on, without the names of its files."""
    said = str(text or '')
    for pattern, words in _FILE_WORDS:
        said = pattern.sub(words, said)
    return said


def judged_any(judged: Mapping[str, Any]) -> bool:
    """Whether the run judged anything of a channel or a part: a count of none is no verdict."""
    return bool(_number(judged.get('judged')))


def met_text(record: Any) -> str:
    """`outcome_summary_text` in a reader's words, a channel or part with nothing judged said so."""
    summary = getattr(record, 'outcome_summary', None)
    if not isinstance(summary, Mapping):
        return outcome_summary_text(record)
    judged = [each for each in summary.get('judged') or () if isinstance(each, Mapping)]
    kept = [each for each in judged if judged_any(each) or each.get('judged') is None]
    if judged and not kept:
        on = service_words(summary.get('judged_on'))
        return 'nothing was judged' + (f'. The test judges {on}' if on else '')
    if record.test == 'twr':
        # which counts its plays from 0 in its files, and from 1 on its screen and in the figures
        kept = [{**each, 'worst': [
            {**play, 'play': play['play'] + 1} if isinstance(play.get('play'), int) else play
            for play in each.get('worst') or ()]} for each in kept]
    plain = SimpleNamespace(outcome_summary={
        **summary, 'judged': kept, 'judged_on': service_words(summary.get('judged_on')) or None})
    said = outcome_summary_text(plain)
    if left := len(judged) - len(kept):
        said += f'; nothing was judged at {left} other{"s" * (left != 1)}'
    return said


#: the fields of these readings, each beside the one of `run_records.FIELDS` it reads better
FIELDS = {
    'run_levels': lambda r: read(r).level_changes_text(),
    'run_interruptions': lambda r: read(r).interruptions_text(),
    'run_alarms': lambda r: events_text(read(r).alarms),
    'run_overloads': lambda r: events_text(read(r).overloads),
    'run_counts': lambda r: read(r).counts_text(),
    'run_met': met_text,
    'run_pulses': lambda r: events_text([e for e in read(r).events if e.kind == 'pulse']),
    'run_steering': lambda r: events_text([e for e in read(r).events if e.kind == 'intent']),
}
