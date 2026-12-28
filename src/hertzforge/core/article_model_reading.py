"""What an article model says, worked out for a reader: how each resonance
moved with level, what the measurement cost the article, which drive
directions each level measured, and the checks made of it as a timeline.

The analysis service's `article_model.*` answers and the report's sections are
both made from these, so the page and the report say the same thing in the
same words. Everything here is read from the model and its ledger; nothing is
judged again. A verdict is the ledger's own.
"""

from __future__ import annotations

import datetime
import itertools
import math
import re
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from ..io.article_model import ArticleModel

#: each verdict in words, as the run screens say it
VERDICTS = {'current': 'Current', 'drifted': 'Drifted', 'changed': 'Changed',
            'not_judged_setup': 'Not Judged (Setup)', 'not_judged_burst': 'Not Judged (Burst)',
            'compared_only': 'Compared Only'}

#: when a check was made
KINDS = {'opening_repeat': 'Opening Survey, Repeated', 'before_test': 'Before a Test',
         'after_test': 'After a Test', 'closing': 'Closing Survey'}

#: the unit and setup that was checked, against the model's
SETUPS = {'same': 'Same unit and setup', 'remounted': 'Same unit, re-mounted',
          'other_unit': 'Another unit', 'partial': 'Only part of the setup matches'}

#: what was done about a check
ACTIONS = {'recorded': 'Recorded', 'model_used': 'The test used the model',
           'ladder_run': 'The test ran its own level ladder',
           'burst_refresh': 'One louder burst was measured in place of the model',
           'burst_repeated': 'The check was run again', 'stopped_for_person':
           'The run stopped for a person', 'accepted_by_person': 'A person let the run go on'}

#: what a change looks like, as the run screens say it
PATTERNS = {
    'resonance_moved': 'A resonance moved: the article or its fixture',
    'resonance_appeared': 'A resonance appeared: the article or its fixture',
    'resonance_gone': 'A resonance is gone: the article or its fixture',
    'damping_changed': 'A resonance kept its frequency and its damping changed: the article or '
                       'its fixture',
    'common_gain': 'One gain explains the change: the input, not the article',
    'one_gauge': 'One gauge disagrees with the rest: that sensor, its cable or its mounting',
    'low_frequency_disagreement': 'The low frequencies disagree: a sensor or the mounting',
    'delay_changed': 'The delay changed: the front end or its configuration',
    'gauge_missing': 'A gauge is missing', 'gauge_saturated': 'A gauge clipped',
    'coherence_lost': 'Coherence was lost',
    'gauge_not_judged': 'A gauge could be judged on too few lines',
    'over_prediction': 'A gauge read far over what the model predicts, so the burst was ended: that '
                       'gauge or its setup',
    'limit_reached': 'A response reached a limit of the test, so the burst was ended: that gauge, '
                     'the setup or the limit',
    'unsorted': 'The change fits none of the known patterns'}

#: how a model was made
MADE = {'model_finder': 'By Model Finder',
        'stored_from_test': 'Stored from a test',
        'refreshed': 'A refresh, kept from a check after a run',
        'converted': 'Converted from a saved identification',
        'computed': "Worked out from a structure's definition, not measured"}

#: the actions of a test that took the model up
USED = ('model_used', 'accepted_by_person')


def _words(table: Mapping[str, str], key: Any) -> str:
    """A code's words; a code of a later version reads as itself."""
    return table.get(key, str(key).replace('_', ' ').capitalize())


def moment(time: Mapping[str, Any]) -> str:
    """A stored time as the clock read where it was written, with its offset;
    in UTC when the offset is not stored."""
    offset = time.get('utc_offset_s')
    zone = datetime.timezone(datetime.timedelta(seconds=offset or 0))
    return datetime.datetime.fromtimestamp(time['unix'], zone).strftime(
        '%Y-%m-%d %H:%M ' + ('UTC' if not offset else 'UTC%z'))


def made_words(model: ArticleModel) -> str:
    """How the model was made, and on what."""
    held = model.header['provenance']
    on = ('' if held['made_by'] == 'computed' else
          ', on the simulator' if held['source'] == 'SIM' else ', on hardware')
    return _words(MADE, held['made_by']) + on


# --- one path at every level --------------------------------------------------------


def path_channels(model: ArticleModel) -> tuple[int, int]:
    """The gauge and the drive shown when none is chosen: the first control
    gauge, or the first gauge when none is a control, and the first drive."""
    gauges = [row for row in model.gauges if row['role'] == 'control'] or model.gauges
    return gauges[0]['channel'], model.drives[0]['channel']


def path_at_levels(model: ArticleModel, gauge: int, drive: int) -> list[dict[str, Any]]:
    """One gauge's response to one drive at every random level, the quietest
    level first.

    Parameters
    ----------
    model : hertzforge.io.article_model.ArticleModel
        The model.
    gauge, drive : int
        The places of the two among `model.gauges` and `model.drives`.

    Returns
    -------
    list of dict
        A row a level: its `level`, `name`, `reached_db` and `asked_db`; how
        many `lines` it has, how many are `not_formed`, and on how many a
        direction is `carried` from another level; and `frf` and `coherence`
        by line, the coherence not a number where the gauge has none.
    """
    rows = []
    for level in sorted(model.random_levels, key=lambda i: (model.overall_db(i), i)):
        formed = model.response(level)
        carried = ~formed.measured & (formed.source >= 0)
        rows.append({'level': level, 'name': f'Level {level}, {model.overall_db(level):+.1f} dB',
                     'reached_db': model.overall_db(level),
                     'asked_db': model.levels[level].get('asked_db'),
                     'lines': len(model.frequency),
                     'not_formed': int(np.count_nonzero(~formed.complete)),
                     'carried': int(np.count_nonzero(carried.any(axis=1))),
                     'frf': formed.frf[:, gauge, drive],
                     'coherence': model.multiple_coherence(level)[:, gauge]})
    return rows


# --- resonances against level -----------------------------------------------------


def resonance_tracks(model: ArticleModel) -> dict[str, Any]:
    """Each resonance's frequency and damping at each level it was found at,
    the quietest level first, and its change from the level before.

    Levels are taken in the order of the response they reached, not of
    measurement. A level with no overall response (sine and pulse) comes after
    the ones that have one. `state` tells the two ways a level can have no
    resonances apart: `not_made` when no table was made there, `none_found`
    when one was and it is empty.

    Parameters
    ----------
    model : hertzforge.io.article_model.ArticleModel
        The model.

    Returns
    -------
    dict
        `made`, whether any level has a table; `levels`, each with its
        `level`, `reached_db` and `state`; and `tracks`, by mode, each with its
        `mode`, `points`, `missing`, the levels that were searched and did not
        have it, and `whole`, the change from its first point to its last (None
        for a single point).
    """
    levels = [{'level': i, 'reached_db': level['reached'].get('overall_db'),
               'state': ('not_made' if 'resonances' not in level else
                         'found' if level['resonances'] else 'none_found')}
              for i, level in enumerate(model.levels)]
    levels.sort(key=lambda row: (row['reached_db'] is None, row['reached_db'] or 0.0,
                                 row['level']))
    points: dict[int, list[dict[str, Any]]] = {}
    first: dict[int, Mapping[str, Any]] = {}
    read: dict[int, Mapping[str, Any]] = {}
    for row in levels:
        for found in model.levels[row['level']].get('resonances', ()):
            mode = int(found['mode'])
            held = points.setdefault(mode, [])
            held.append({'level': row['level'], 'reached_db': row['reached_db'],
                         'f_hz': found['f_hz'], 'damping_ratio': found['damping_ratio'],
                         'change': _change(read[mode], found) if held else None})
            first.setdefault(mode, found)
            read[mode] = found
    searched = [row['level'] for row in levels if row['state'] != 'not_made']
    tracks = [{'mode': mode, 'points': held,
               'missing': [i for i in searched if i not in {p['level'] for p in held}],
               'whole': _change(first[mode], read[mode]) if len(held) > 1 else None}
              for mode, held in points.items()]
    tracks.sort(key=lambda track: (track['points'][0]['f_hz'], track['mode']))
    return {'made': any(row['state'] != 'not_made' for row in levels), 'levels': levels,
            'tracks': tracks}


#: A change of frequency is told when it is at least this many times the root sum square of
#: the two standard errors. `TOLD_ERRORS` in the article model crate's `check.rs` is the same
#: number, and gives the measurements it comes from.
TOLD_ERRORS = 4.0


def _change(before: Mapping[str, Any], now: Mapping[str, Any]) -> dict[str, Any]:
    """The change between two readings of a resonance, the smallest they can tell, and whether
    it is told. The last two are None when a reading does not give its error."""
    change = now['f_hz'] - before['f_hz']
    told_from = None
    if 'f_error_hz' in before and 'f_error_hz' in now:
        told_from = TOLD_ERRORS * math.hypot(before['f_error_hz'], now['f_error_hz'])
    return {'f_hz': change,
            'f_percent': 100.0 * (now['f_hz'] / before['f_hz'] - 1.0),
            'told_percent': None if told_from is None else 100.0 * told_from / before['f_hz'],
            'changed': None if told_from is None else abs(change) >= told_from,
            'damping_ratio': now['damping_ratio'] - before['damping_ratio']}


def whole_words(tracks: Mapping[str, Any]) -> str:
    """How far each resonance changed from the first level it was found at to the last, in a
    sentence. A change no larger than the readings can tell is named as none."""
    said = []
    for track in tracks['tracks']:
        change = track['whole']
        if change is None:
            continue
        name = f'resonance {track["mode"]}'
        if change['changed'] is False:
            said.append(f'{name} no change told, from {change["told_percent"]:.2g}%')
        else:
            said.append(f'{name} {change["f_percent"]:+.2f}%')
    return f'From the first level to the last: {", ".join(said)}.' if said else ''


# --- what the measurement cost ----------------------------------------------------


def exposure(model: ArticleModel) -> dict[str, Any]:
    """The time the article was driven to make the model, a row for each level
    and for each survey and burst no level holds.

    A survey or burst kept as a level is that level's time and is not counted
    twice. A model made by a climb has every closing survey that was taken, and
    the bursts that were cut or held, from the climb's own record. A
    time worked out from the averaged record alone is a lower bound, and so is
    the total it goes into.

    Parameters
    ----------
    model : hertzforge.io.article_model.ArticleModel
        The model.

    Returns
    -------
    dict
        `rows`, `total_s` and `lower_bound`. A row has `what` (`level`,
        `opening`, `burst` or `closing`), `level` (for a survey, the level at
        whose response it ran; None for a burst), `time_at_level_s`,
        `lower_bound`, for a burst its `asked_db`, and for a level its `kind`,
        `asked_db`, `reached_db`, `statistic`, `gauges` and `drive_rms_v`.
    """
    rows: list[dict[str, Any]] = []
    for i, level in enumerate(model.levels):
        reached = level['reached']
        rows.append({'what': 'level', 'level': i, 'time_at_level_s': level['time_at_level_s'],
                     'lower_bound': level['time_basis'] != 'measured',
                     'kind': level['signal']['kind'], 'asked_db': level.get('asked_db'),
                     'reached_db': reached.get('overall_db'), 'statistic': reached['statistic'],
                     'gauges': reached['gauges'], 'drive_rms_v': level['drive_rms_v']})
    surveys = model.header.get('surveys', {})
    climb = model.header.get('climb', {})
    driven = climb.get('exposure', ())
    rows += [{'what': 'opening', 'level': surveys['reference_level'],
              'time_at_level_s': survey['time_at_level_s'], 'lower_bound': False}
             for survey in surveys.get('opening', ()) if 'level' not in survey]
    for part in driven:
        if part['part'] == 'burst' and 'level' not in (burst := climb['bursts'][part['burst']]):
            rows.append({'what': 'burst', 'level': None, 'time_at_level_s': part['time_s'],
                         'lower_bound': False, 'asked_db': _asked(climb, burst),
                         **({'left_out': True} if burst['outcome'] == 'stopped' else {})})
    closing = [part['time_s'] for part in driven if part['part'] == 'closing_survey']
    if not closing and 'closing' in surveys and 'level' not in surveys['closing']:
        closing = [surveys['closing']['time_at_level_s']]
    rows += [{'what': 'closing', 'level': surveys['reference_level'], 'time_at_level_s': time_s,
              'lower_bound': False} for time_s in closing]
    if closing and climb.get('ended') == 'stopped' and 'closing_reading' not in surveys:
        # The run ended in its first closing survey, so none of them gave a reading.
        rows[-1]['left_out'] = True
    return {'rows': rows, 'total_s': float(sum(row['time_at_level_s'] for row in rows)),
            'lower_bound': any(row['lower_bound'] for row in rows)}


# --- how the climb went --------------------------------------------------------------

#: how a climb ended
ENDED = {'completed': 'Every level it could reach was measured.',
         'budget': 'It ended early: the time or the bursts allowed were used up.',
         'refused': 'It ended early: the next level was not allowed.',
         'stopped': 'It ended early: a limit, a person or a fault ended it.'}

#: how a note begins that names what the end of the run broke off (the control
#: service's `model_finder::run::LEFT_OUT`)
LEFT_OUT = 'Not finished, left out: '

#: what a climb's levels are worth to whoever uses the model
MEANS = ('Model Finder reports what it played; it does not certify any level as safe for another '
         'signal. On an article with two states at one drive level no protection can bound how far '
         'or how long a response goes over its limit: the ceiling a person types bounds only what '
         'the climb itself plays.')

#: what an abrupt change means for whoever uses the model
ABRUPT = ('The response jumped between levels here. Do not rely on the model between this level '
          'and the one below it, or above it, until what changed is known.')


#: said after a movement of a resonance the level itself has no reading of, so that the sentence
#: and the table of resonances, which has it as not found there, are read as one thing. The run
#: that makes a model says the same in these words; an older one left them out
NO_PEAK = ('Its own peak was not found at this level, so the movement is read from the response '
           'around it.')


def _with_no_peak(model: ArticleModel, burst: Mapping[str, Any]) -> list[str]:
    """A burst's reasons as recorded, the ones that say a resonance moved which
    its level did not find followed by `NO_PEAK`."""
    level = burst.get('level')
    found = (None if level is None else model.levels[level].get('resonances'))
    out = []
    for reason in burst.get('reasons', ()):
        moved = re.match(r'Resonance (\d+)\b.*\bmoved\b', reason)
        gone = (moved is not None and found is not None
                and int(moved[1]) not in {row['mode'] for row in found})
        out.append(f'{reason} {NO_PEAK}' if gone and NO_PEAK not in reason else reason)
    return out


#: how the closing survey read when the model was stored: a word, a mark, and
#: what was measured. None says why
CLOSING = {
    'unchanged': ('Unchanged by This Run', 'pass',
                  'The closing survey matched the opening one.'),
    'not_back': ('Not Back Within the Time Allowed', 'returning',
                 ('No closing survey matched the opening one within the time or the exposure '
                  'allowed. That does not say whether the article will come back.')),
    'different': ('Different at the End of the Run', 'warn',
                  ('The closing surveys did not match the opening one and did not see it coming '
                   'back. A low-level survey later will show whether it recovers.')),
    'not_judged': ('Not Judged', 'unknown',
                   'The closing survey could not be compared with the opening one.')}

#: the mark of a survey taken after the climb, by its verdict
AGAIN = {'current': 'pass', 'different': 'warn'}


def _asked(climb: Mapping[str, Any], burst: Mapping[str, Any]) -> float:
    """What a burst was asked for against the model's level reference, as a
    level says it; the climb's record has it against the climb's ceiling."""
    return float(burst['asked_db'] + 20.0 * np.log10(climb['ceiling_share']))


def climb(model: ArticleModel, later: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any] | None:
    """How the climb that made the model went, for a reader who must decide
    whether to use it.

    Parameters
    ----------
    model : hertzforge.io.article_model.ArticleModel
        The model.
    later : sequence of mapping, optional
        The surveys taken of the article after the climb, as its run's log has
        them (`io.article_model_files.later_surveys`).

    Returns
    -------
    dict or None
        `ended` and `ended_words`; `abrupt`, a row for each burst whose
        response jumped, with its `asked_db`, the same `from_ceiling_db`, as
        the run named it, the `level` that holds it (None when none does) and
        the `reasons` recorded, `NO_PEAK` after a movement of a resonance that
        level has no reading of; `abrupt_words`, what that
        means (None with no such burst); `left_out`, a sentence for each burst
        or survey the end of the run broke off, which the model has no reading
        of; `notes`, the maker's other ones, which
        say who released a hold and how the closing survey came out; `closing`,
        how the closing survey read when the model was stored (`state`,
        `label`, `mark` and `message`; None when the model does not say); and
        `again`, each later survey's `when`, `by`, `label`, `mark` and
        `message`; `typed_words`, the ceiling a person typed for the article
        and the highest level played (None when nobody typed one); and
        `means`, what the climb does not say. None for a model no climb made.
    """
    held = model.header.get('climb')
    if held is None:
        return None
    abrupt = [{'asked_db': _asked(held, burst), 'from_ceiling_db': float(burst['asked_db']),
               'level': burst.get('level'),
               'reasons': _with_no_peak(model, burst)}
              for burst in held['bursts'] if burst.get('verdict', {}).get('step') == 'abrupt']
    notes = held.get('notes', ())
    left_out = [note for note in notes if note.startswith(LEFT_OUT)]
    if not left_out:
        left_out = [f'{LEFT_OUT}the burst asked for {_asked(held, burst):+.1f} dB.'
                    for burst in held['bursts']
                    if burst['outcome'] == 'stopped' and 'level' not in burst]
    return {'ended': held['ended'], 'ended_words': _words(ENDED, held['ended']),
            'abrupt': abrupt, 'abrupt_words': ABRUPT if abrupt else None, 'left_out': left_out,
            'notes': [note for note in notes if not note.startswith(LEFT_OUT)], 'closing': _closing(model, held.get('closing_state')),
            'again': [_again(survey, model.header['provenance']['measured'].get('utc_offset_s'))
                      for survey in later],
            'typed_words': _typed(held.get('typed_ceiling')), 'means': MEANS}


def _typed(held: Mapping[str, Any] | None) -> str | None:
    """The ceilings a person typed, in order, and the highest level the climb
    played, in percent of the highest test's response."""
    if held is None:
        return None
    first, *lowered = held['typed']
    words = f'Ceiling typed by {first["by"]}: {100 * first["share"]:.4g}% of the highest test'
    words += ''.join(f', lowered to {100 * entry["share"]:.4g}% by {entry["by"]}' for entry in lowered)
    top = held.get('highest_share')
    return words + ('. No level was played.' if top is None
                    else f'. Highest level played: {100 * top:.3g}%.')


def _closing(model: ArticleModel, state: str | None) -> dict[str, str] | None:
    from ..io.article_model import _judged

    if state is None:
        return None
    label, mark, message = CLOSING.get(state, (state, 'unknown', ''))
    surveys = model.header['surveys']
    if state == 'different' and _judged(surveys['closing_reading'], surveys['gates']) == 'changed':
        mark = 'fail'  # by its size, as the run's own page marks it
    return {'state': state, 'label': label, 'mark': mark, 'message': message}


def _again(survey: Mapping[str, Any], offset_s: float | None) -> dict[str, str]:
    mark = 'fail' if survey.get('size') == 'changed' else AGAIN.get(survey['verdict'], 'unknown')
    return {'when': moment({'unix': survey['started_unix'],
                            'utc_offset_s': offset_s}), 'by': str(survey.get('by') or ''),
            'label': survey['label'], 'mark': mark, 'message': survey['message']}


# --- which directions were measured -----------------------------------------------

#: the most spans of lines a level's record is given in
SPANS = 400


def directions(model: ArticleModel) -> list[dict[str, Any]]:
    """For each random level, which drive directions it measured, line by line.

    Parameters
    ----------
    model : hertzforge.io.article_model.ArticleModel
        The model.

    Returns
    -------
    list of dict
        A row for each random level, its `level`, `reached_db`, and by
        direction, the strongest first, `strengths`: how many lines it was
        `measured` on, how many it is `carried` on (by the level it is from)
        and how many it is `unknown` on. `spans` are the runs of lines on which
        every direction has one source: `low_hz`, `high_hz` and `sources`, the
        level each direction is from, -1 where it is not known. `spans` is None
        past `SPANS` of them, where a list would say nothing.
    """
    out = []
    for level in model.random_levels:
        source = model.response(level).source
        x = model.frequency
        cuts = [0, *(np.flatnonzero(np.any(np.diff(source, axis=0) != 0, axis=1)) + 1),
                len(source)]
        spans = [{'low_hz': float(x[a]), 'high_hz': float(x[b - 1]),
                  'sources': [int(s) for s in source[a]]}
                 for a, b in itertools.pairwise(cuts)]
        strengths = []
        for j in range(source.shape[1]):
            column = source[:, j]
            others = [int(s) for s in np.unique(column) if s >= 0 and s != level]
            strengths.append({'measured': int(np.count_nonzero(column == level)),
                              'carried': [{'level': s, 'lines': int(np.count_nonzero(column == s))}
                                          for s in others],
                              'unknown': int(np.count_nonzero(column < 0))})
        out.append({'level': level, 'reached_db': model.overall_db(level), 'lines': len(source),
                    'strengths': strengths, 'spans': spans if len(spans) <= SPANS else None})
    return out


# --- the checks, as a timeline ----------------------------------------------------


def timeline(ledger: Mapping[str, Any]) -> dict[str, Any]:
    """The checks made of a model, oldest first, each in words.

    Parameters
    ----------
    ledger : mapping
        The model's check ledger, checked.

    Returns
    -------
    dict
        `verdict` and `verdict_words`, the model's last own verdict (None when
        it has not been checked on its own unit and setup); `own`, that
        entry's `seq`; `checks`; and `used`, the tests that took the model up.
    """
    from ..io.article_model import last_own

    last = last_own(ledger)
    checks = [_check(entry) for entry in ledger['entries']]
    used = [{'seq': entry['seq'], 'time': entry['time'], 'when': moment(entry['time']),
             'run': entry['run'], 'source': entry['source'],
             'person': entry['action'].get('person')}
            for entry in ledger['entries'] if entry['action']['kind'] in USED]
    return {'verdict': None if last is None else last['verdict'],
            'verdict_words': None if last is None else _words(VERDICTS, last['verdict']),
            'own': None if last is None else last['seq'], 'checks': checks, 'used': used}


def copies(ledger: Mapping[str, Any],
           others: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The checks other copies of a model have and this one has not.

    Each copy of a model has a ledger of its own, and a series checks its own
    copy, so this one's ledger says nothing of those checks.

    Parameters
    ----------
    ledger : mapping
        The ledger of the copy that is read.
    others : mapping
        The ledger of each other copy, by the copy's folder.

    Returns
    -------
    list of dict
        For each copy with a check this one has not, the latest checked first:
        `folder`, `checks`, how many those are, and the last one's `when`,
        `verdict_words`, `setup` and `setup_words`.
    """
    here = ledger['entries']
    found = [(folder, [entry for entry in other['entries'] if entry not in here])
             for folder, other in others.items()]
    found = sorted((f for f in found if f[1]), key=lambda f: (-f[1][-1]['time']['unix'], f[0]))
    return [{'folder': folder, 'checks': len(entries), 'when': moment(entries[-1]['time']),
             'verdict_words': _words(VERDICTS, entries[-1]['verdict']),
             'setup': entries[-1]['setup'], 'setup_words': _words(SETUPS, entries[-1]['setup'])}
            for folder, entries in found]


def _check(entry: Mapping[str, Any]) -> dict[str, Any]:
    action = entry['action']
    out = {'seq': entry['seq'], 'time': entry['time'], 'when': moment(entry['time']),
           'kind': entry['kind'], 'kind_words': _words(KINDS, entry['kind']),
           'source': entry['source'], 'run': entry['run'], 'setup': entry['setup'],
           'setup_words': _words(SETUPS, entry['setup']),
           'unit_serial': entry.get('checked', {}).get('unit_serial'),
           'declared_by': entry.get('declared_by'), 'verdict': entry['verdict'],
           'verdict_words': _words(VERDICTS, entry['verdict']), 'found': found(entry),
           'action': action['kind'], 'action_words': _words(ACTIONS, action['kind']),
           'child_model': action.get('child_model'), 'person': action.get('person'),
           'note': action.get('note'), 'reading': None}
    if 'reading' in entry:
        reading = entry['reading']
        out['reading'] = {'worst_third_octave': reading['worst_third_octave'],
                          'worst_gauge': reading.get('worst_gauge'),
                          'whole_band_median': reading['whole_band_median'],
                          'current_below': entry['gates']['current_below'],
                          'changed_above': entry['gates']['changed_above']}
    return out


def time_words(seconds: float, lower_bound: bool = False) -> str:
    """A time driven as the model's page writes it: seconds under two minutes,
    then minutes and seconds.

    Parameters
    ----------
    seconds : float
        The time.
    lower_bound : bool
        The time is known only to be at least this.

    Returns
    -------
    str
        The words.
    """
    if seconds < 120.0:
        words = f'{round(seconds, 1):g} s'
    else:
        whole = int(seconds + 0.5)
        words = f'{whole // 60} min {whole % 60} s'
    return f'at least {words}' if lower_bound else words


def _percent(share: float) -> str:
    """A reading or a gate as the Model Finder's screen writes it."""
    return f'{100.0 * share:.1f}%'


def found(entry: Mapping[str, Any]) -> list[str]:
    """What a check found, a sentence for each thing: how far off it read,
    what the change looks like and how far it reaches."""
    said: list[str] = []
    reading = entry.get('reading')
    if reading is not None:
        worst, gauge = reading['worst_third_octave'], reading.get('worst_gauge')
        gates = entry['gates']
        said.append(f'The worst third-octave band differs by {_percent(worst["value"])}, at '
                    f'{worst["center_hz"]:g} Hz.')
        if gauge is not None:
            said.append(f'The worst gauge by itself, channel {gauge["channel"]}, differs by '
                        f'{_percent(gauge["value"])}, at {gauge["center_hz"]:g} Hz.')
        said.append(f'The gates are {_percent(gates["current_below"])} and '
                    f'{_percent(gates["changed_above"])}.')
        said += [f'Resonance {row["mode"]} went from {row["f_before_hz"]:.5g} to '
                 f'{row["f_after_hz"]:.5g} Hz ({row["shift_percent"]:+.2f}%).'
                 for row in reading['resonance_shifts'] if row.get('moved')]
        said += [f'A resonance appeared at {row["f_hz"]:.5g} Hz.'
                 for row in reading['resonances_appeared']]
        said += [f'Resonance {row["mode"]}, at {row["f_hz"]:.5g} Hz, is gone.'
                 for row in reading['resonances_gone']]
        aside = bands_words(reading.get('bands_not_judged', ()))
        if aside:
            said.append(f'{aside[0].upper()}{aside[1:]}.')
    said += [_pattern(row) for row in entry['sorting']]
    reach = _extent(entry.get('extent'))
    return [*said, reach] if reach else said


def _listed(values: Sequence[Any]) -> str:
    said = [f'{value:g}' for value in values]
    return said[0] if len(said) == 1 else f'{", ".join(said[:-1])} and {said[-1]}'


def _bands(some: Sequence[Mapping[str, Any]]) -> str:
    at = sorted(band['center_hz'] for band in some)
    if len(at) > 3:
        return f'{len(at)} bands from {at[0]:g} to {at[-1]:g} Hz'
    return f'the {_listed(at)} Hz band{"s" if len(at) > 1 else ""}'


def bands_words(bands: Sequence[Mapping[str, Any]]) -> str:
    """The bands a check could not judge, and why, as a clause; empty when it judged them all."""
    if not bands:
        return ''
    whole = [band for band in bands if band['whole']]
    rest = [band for band in bands if not band['whole']]
    said = [_bands(whole)] if whole else []
    if rest:
        channels = sorted({g for band in rest for g in band.get('gauges', ())})
        said.append(f'{_bands(rest)} of channel{"s" if len(channels) > 1 else ""} '
                    f'{_listed(channels)}')
    them = 'them' if len(bands) > 1 else 'it'
    modes = sorted({mode for band in bands for mode in band.get('modes', ())})
    held = '' if not modes else (f', and resonance{"s" if len(modes) > 1 else ""} {_listed(modes)} '
                                 f'{"are" if len(modes) > 1 else "is"} in {them}')
    return f'{", and ".join(said)} could not be judged: noise alone could make {them}{held}'


def _gauge(gauge: Mapping[str, Any]) -> str:
    at = f' at {gauge["node"]}{gauge["direction"]}' if 'node' in gauge else ''
    return f'channel {gauge["channel"]}{at}'


def _pattern(row: Mapping[str, Any]) -> str:
    more = []
    if row.get('gauges'):
        more.append(', '.join(_gauge(gauge) for gauge in row['gauges']))
    if row.get('modes'):
        modes: Sequence[int] = row['modes']
        more.append(f'resonance{"s" * (len(modes) != 1)} {", ".join(map(str, modes))}')
    if 'gain_change_db' in row:
        more.append(f'{row["gain_change_db"]:+.2f} dB')
    if 'delay_change_s' in row:
        more.append(f'{row["delay_change_s"] * 1e6:.3g} microseconds')
    if row.get('note'):
        more.append(row['note'])
    return _words(PATTERNS, row['pattern']) + (f' ({"; ".join(more)})' if more else '') + '.'


def _extent(extent: Mapping[str, Any] | None) -> str | None:
    kind = (extent or {}).get('kind')
    if extent is None or kind is None:
        return None
    if kind == 'nowhere':
        return 'The change is under the lower gate everywhere, or no more than noise.'
    if kind == 'one_gauge':
        return f'The change is on one gauge: {_gauge(extent["gauge"])}.'
    if kind == 'one_drive':
        return f'The change is from one drive: channel {extent["drive"]}.'
    if kind == 'one_band':
        low, high = extent['first_center_hz'], extent['last_center_hz']
        return (f'The change is in one third-octave band, at {low:g} Hz.' if low == high else
                f'The change is in one part of the band, {low:g} to {high:g} Hz.')
    if kind == 'everywhere':
        return 'The change is wider than one gauge, one drive or one part of the band.'
    return None
