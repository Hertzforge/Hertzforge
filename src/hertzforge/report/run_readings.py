"""A run record as a new report reads it, where the first readings (`run_records.FIELDS`) fell short:
every alarm wherever a module keeps it, the level a run started at, one clock, and words for the
control service's names of its own files.

A report holds the names of the fields it reads, and one made before goes on reading as it did, so
each of these has a name of its own, starting `run_`."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from itertools import pairwise
from types import SimpleNamespace
from typing import Any

import numpy as np

from .run_records import (
    NOT_RECORDED,
    Event,
    RunFacts,
    _array,
    _db,
    _number,
    _plural,
    events_text,
    facts,
    log_events,
    mixed_parts_text,
    outcome_summary_text,
    start_text,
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


# ---- the verdict, once ---------------------------------------------------------------

#: the tests that are judged against a tolerance: a run of another has no verdict to give
JUDGED = frozenset({'random', 'mimo_random', 'sine', 'mimo_sine', 'mixed', 'mimo_mixed',
                    'classical_shock', 'srs', 'mimo_shock', 'twr', 'mimo_twr'})

#: the tests whose files count their pulses from 0, where their screens and figures count from 1
_PULSED = frozenset({'classical_shock', 'srs', 'mimo_shock'})


def _counted_from_one(record: Any, summary: Mapping[str, Any]) -> dict[str, Any]:
    """An outcome summary with its pulses numbered as the figures and the screen number them."""
    if record.test not in _PULSED:
        return dict(summary)
    judged = [{**each, 'worst': [
        {**one, 'pulse': one['pulse'] + 1}
        if isinstance(one, Mapping) and isinstance(one.get('pulse'), int) else one
        for one in each.get('worst') or ()]} if isinstance(each, Mapping) else each
        for each in summary.get('judged') or ()]
    on = re.sub(r'\bpulse (\d+)', lambda n: f'pulse {int(n[1]) + 1}',
                str(summary.get('judged_on') or ''))
    return {**summary, 'judged': judged, 'judged_on': on or None}


def _parts_named(record: Any, summary: Mapping[str, Any]) -> dict[str, Any]:
    """An outcome summary with its tones and narrowbands called as the report's levels call them,
    where the run's files give them the setup's own short names."""
    names = {str(short): f'{what} {k + 1}'
             for result, held, what in (('tone_levels', 'tones', 'tone'),
                                        ('band_levels', 'bands', 'narrowband'))
             for k, short in enumerate((record.results.get(result) or {}).get(held)
                                       or (record.results.get(result) or {}).get('parts') or ())}
    return {**summary, 'judged': [
        {**each, 'label': names.get(str(each.get('label')), each.get('label'))}
        if isinstance(each, Mapping) else each for each in summary.get('judged') or ()]}


def alarms_text(record: Any) -> str:
    """Every alarm. A Mixed Mode floor's is of its lines, and the error kept beside it is of its rms
    level: said to be the worst of the alarm, a hundredth of a decibel read as the reason for it."""
    return '; '.join(re.sub(r'(outside its alarm band in .*?), worst (\S+ dB)$',
                            r'\1; its rms level was then \2 from its reference at most', said)
                     if ': floor outside' in said else said
                     for said in events_text(read(record).alarms).split('; '))


def parts_text(record: Any) -> str:
    """Each part of a Mixed Mode run at its last point (`run_records.mixed_parts_text`). The floor's
    level is read over the lines no tone or narrowband has and its reference over all of them, so
    the two are not set beside each other: its error, over the same lines of both, is given."""
    return re.sub(r'the floor: \S+ .*? measured, .*? its reference, error (\S+ dB)',
                  r'the floor: \1 from its reference, over the lines no tone or narrowband has',
                  mixed_parts_text(record))


def judged_something(record: Any) -> bool:
    """Whether the run judged anything against a tolerance."""
    summary = getattr(record, 'outcome_summary', None)
    return isinstance(summary, Mapping) and any(
        judged_any(each) for each in summary.get('judged') or () if isinstance(each, Mapping))


def judgment_text(record: Any) -> str:
    """What was judged and how it came out, without the time at full level, which has its own line
    (`full_level_text`): the summary counts that from the change of level, the log from the level
    being reached."""
    summary = getattr(record, 'outcome_summary', None)
    if not isinstance(summary, Mapping):
        return met_text(record)
    if not judged_something(record):
        on = service_words(summary.get('judged_on'))
        return (on or 'nothing was judged against a tolerance'
                if not on or on.startswith('nothing') else f'nothing was judged. The test judges {on}')
    said = met_text(SimpleNamespace(test=record.test, outcome_summary={
        **_counted_from_one(record, _parts_named(record, summary)), 'full_level_s': None}))
    said = said.replace('at every chunk at full level', 'all the time at full level')
    if record.test in ('random', 'mixed'):
        # the band these are counted in is the alarm's; a figure's lines out are the abort's
        said = re.sub(r' within ([+-][\d.]+/[+-][\d.]+ dB)', r' within the alarm limits \1', said)
    said = re.sub(r'\bof 1 (line|point|pulse|play|band)s\b', r'of 1 \1', said)
    return said.replace('(judged on the floor on the spectra', '(the floor judged on the spectra')


def verdict_text(record: Any) -> str:
    """The controller's verdict on the run, in a few words, or that there is none and why."""
    summary = getattr(record, 'outcome_summary', None)
    within = summary.get('all_within') if isinstance(summary, Mapping) else None
    if within is None or not judged_something(record):
        return 'none: nothing was judged at full level'
    ended = '' if record.outcome == 'completed' else ', but the test did not run to its end'
    return ('within its tolerances' if within else 'outside its tolerances') + ended


# ---- who, when and at what level ---------------------------------------------------

def operator_text(record: Any) -> str:
    """The operator the setup names. A program that had control of the station is no operator."""
    found = facts(record)
    if found.operator != NOT_RECORDED:
        return found.operator
    who = ', '.join(found.had_control)
    return 'not given when the run was set up' + (f' ({who} had control of the station)'
                                                  if who else '')


def started_text(record: Any) -> str:
    """When the run started, to the second, with the station's offset from UTC."""
    text = start_text(record.manifest)
    if not text:
        return NOT_RECORDED
    at = datetime.fromisoformat(text)
    offset = at.strftime('%z')
    return f'{at:%Y-%m-%d %H:%M:%S} (UTC{offset[:3]}:{offset[3:5]})'


def level_times(record: Any) -> tuple[tuple[float | None, float], ...]:
    """Each level the run played at and when it was asked for, the first with them: some modules log
    that one only as what the setup's schedule says it is."""
    found = read(record)
    levels = found.levels or found.fired
    planned = (record.resolved.get('schedule') or {}).get('levels')
    first = (_number(planned[0].get('db')) if isinstance(planned, list) and planned
             and isinstance(planned[0], Mapping) else None)
    starts = [at for state in ('engaged', 'floor_only')
              if (at := _reached(found.events, state)) is not None]
    if first is None or not starts or found.fired or (levels and levels[0][1] == first):
        return tuple(levels)
    return ((min(starts), first), *levels)


def level_times_text(record: Any) -> str:
    """The levels in order on one clock, the recorded time, which the figures' time axis is."""
    levels = level_times(record)
    if not levels:
        return 'no level in the run record'
    # a pulse or a play is logged when it has been made, a continuous level when it is asked for
    word = 'at' if read(record).fired else 'from'
    return ', '.join(f'{_db(round(level, 3))} ' + ('at a time not recorded' if at is None
                                                   else f'{word} {at:.1f} s')
                     for at, level in levels) + ', in recorded time from the start of the run'


def full_level_span(record: Any) -> tuple[float, float] | None:
    """From when to when (seconds of recorded time) the run was at full level, by its log; None
    where it did not come to it or its log does not say."""
    events = read(record).events
    start = _reached(events, 'full_level')
    end = next((e.at_s for e in events if e.kind == 'state'
                and e.data.get('from') == 'full_level' and e.at_s is not None), None)
    return None if start is None or end is None or end <= start else (start, end)


def full_level_text(record: Any) -> str:
    """How long the run was at full level and between which times."""
    span = full_level_span(record)
    if span is not None:
        return f'{span[1] - span[0]:.4g} s, from {span[0]:.1f} s to {span[1]:.1f} s'
    held = _number((getattr(record, 'outcome_summary', None) or {}).get('full_level_s'))
    return 'not reached' if held is None else f'{held:g} s'


def required_pulse_text(record: Any) -> str:
    """The pulse a classical shock required and its tolerances."""
    from .run_shock import required_text

    return required_text(record)


def standing_text(record: Any) -> str:
    """How the specification the setup was seeded from stood then, where the setup's notes say."""
    from ..io.seeds import SEEDED_FROM, standing_in

    said = standing_in(record.manifest.get('notes'))
    return '' if said is None else said.removeprefix(SEEDED_FROM).rstrip('.')


def highpass_text(record: Any) -> str:
    """What TWR's own high-pass did to the waveform it was given, as the run's setup says it, with
    the waveform's peak and rms either side of it; '' for a run whose setup does not say."""
    found = (record.setup.get('derived') or {}).get('highpass') or {}
    said = str(found.get('message') or '')
    if said and found.get('corner_hz') is not None:
        said += ' The error of each play is against the waveform as filtered.'
    return said


def above_spec_text(record: Any) -> str:
    """That the run's setup goes above its test spec, what that comes to, and when the run went
    there; '' for a run that stays at or under it."""
    found = (record.setup.get('derived') or {}).get('above_spec') or {}
    said = str(found.get('message') or '')
    if not said:
        return ''
    scale = ((record.setup.get('derived') or {}).get('scale') or {}).get('db') or 0.0
    over = [(at, level) for at, level in level_times(record) if level > 0 or round(level + scale, 3) > 0]
    if not over:
        return f'{said} It ended before it went above the spec'
    return f'{said} It went above the spec ' + ', '.join(
        f'at {_db(round(level, 3))}' + ('' if at is None else f' from {at:.1f} s') for at, level in over)


def spec_scale_text(record: Any) -> str:
    """How the run's test spec was scaled and what that made of it; '' for one run as it was given."""
    return str(((record.setup.get('derived') or {}).get('scale') or {}).get('message') or '')


def levels_off_text(record: Any) -> str:
    """The levels whose alarms or aborts on the control were switched off, as the run's setup has
    them, and what stayed on; '' for a run with both on at every level."""
    lists = [(kept.get(part) or {}) for kept in (record.resolved, record.setup.get('config') or {})
             for part in ('schedule', 'ladder') if isinstance(kept.get(part) or {}, Mapping)]
    said = []
    for key, word in (('alarms_off_db', 'alarms'), ('aborts_off_db', 'aborts')):
        levels = next((each[key] for each in lists if each.get(key)), [])
        named = [_db(float(level)) for level in levels if _number(level) is not None]
        if named:
            said.append(f'{word} at ' + ', '.join(named[:-1]) + (' and ' if named[1:] else '')
                        + named[-1])
    if not said:
        return ''
    text = '; '.join(said)
    return (f'{text[0].upper()}{text[1:]}. The drive limits, each channel\'s own abort and the limit '
            'channels were on at every level')


#: the mark of each state a specification may have been in, as the setup's screen has it, by how the
#: sentence of `io.seeds.standing_of` says it after the name. A name may hold a comma or a quote.
_STANDING_MARKS = (
    (re.compile(r'", revision [^\s,]+, which is superseded by '), 'Superseded'),
    (re.compile(r'", (?:revision [^\s,]+|an? [a-z ]+ that is not issued), which (?:was changed|rests on '
                r'what changed) since '), 'Changed since issue'),
    (re.compile(r'", an? [a-z ]+ that is not issued$'), 'Not issued'))


def standing_mark(record: Any) -> str:
    """That standing in a word or two, for a reader who reads no further; '' where the sentence
    says none of them."""
    said = standing_text(record)
    return next((mark for pattern, mark in _STANDING_MARKS if pattern.search(said)), '')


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
    'run_operator': operator_text,
    'run_start': started_text,
    'run_level_times': level_times_text,
    'run_full_level': full_level_text,
    'run_judgment': judgment_text,
    'run_verdict': verdict_text,
    'run_standing': standing_text,
    'run_highpass': highpass_text,
    'run_above_spec': above_spec_text,
    'run_levels_off': levels_off_text,
    'run_spec_scale': spec_scale_text,
    'run_alarm_list': alarms_text,
    'run_parts': parts_text,
    'run_pulse_required': required_pulse_text,
}
