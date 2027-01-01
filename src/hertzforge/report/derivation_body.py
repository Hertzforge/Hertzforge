"""The body of a derivation report: from the data to the line, for a reader who was not there.

`derivation.content` says what a record holds; this lays it out. One fact is said once: a note a
step repeats, a finding of many channels and a choice of the same person are each one line, with a
table of where they hold. What a step wrote by a name only code has is put in words (`_key`), and
a reading for each channel is a table in the units the page is in."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from ..core.derivation import CHECKS, STAGES
from ..core.ranges import hertz, low_to_high
from ..core.specify_findings import SEVERITIES, SpecifyFinding
from ..core.wording import RIGID_MISFIT, count_of, unmarked
from ..units import SI, UnitError, dimension_of, plain_unit
from . import labels, shown
from .markdown import exactly, literal

#: the most bands a note's line names; of more, how many there are, their ends and the widest
BANDS_NAMED = 8
#: the most entries of one reading set in a line; more are a table
IN_A_LINE = 3
#: the most channels named beside a record; of more, how many
NAMED_IN_A_LINE = 4
#: the most numbers of one value written out
NUMBERS_NAMED = 12
#: the most pairs of channels each drawn and each listed, this project's own choice; of more, the
#: map of all of them, those most coherent drawn, and a line to a channel
PAIRS_DRAWN, PAIRS_LISTED = 12, 66
MOST_COHERENT = 6
#: what a key of a reading says it is in, by its end: the unit as text, or the dimension a page
#: shows in its own unit
_UNITS = (('_m_per_s2', ('', 'acceleration')), ('_m_per_s', ('', 'velocity')),
          ('_percent', ('%', '')), ('_deg', ('degrees', '')), ('_db', ('dB', '')),
          ('_hz', ('Hz', '')), ('_s', ('s', '')), ('_m', ('', 'length')), ('_n', ('', 'force')),
          ('_v', ('V', '')))
#: keys of readings in the words a reader knows them by, with a unit where the key says none
_WORDS = {
    'crest': ('Crest factor TE is read at', ''),
    'effective': ('Effective duration Te', 's'),
    'concentrated': ('Duration of the concentrated part TE', 's'),
    'kurtosis': ('Kurtosis', ''), 'measured': ('As measured', ''), 'reference': ('Reference', ''),
    'service_duration': ('Time in service', 's'), 'test_seconds': ('Time on test', 's'),
    'price': ('Price of the compression', ''), 'compression_db': ('Level raised by the compression',
                                                                  'dB'),
    'price_db': ('Extreme response over the service', 'dB'),
    'srs': ('Shock response spectra read at', ''), 'q': ('Q', ''),
    'b': ('Fatigue exponent b', ''), 'high_pass': ('High-pass', 'Hz'),
    'low_pass': ('Low-pass', 'Hz'), 'segment': ('Segment', 's'),
    'test_duration': ('Time on test', 's'),
    'per_octave': ('Points to an octave', ''), 'low': ('From', 'Hz'), 'high': ('To', 'Hz'),
    'validity_band': ('Model valid in', 'Hz'), 'limited': ('Limited motions', ''),
    'free': ('Free motions', ''), 'floor_governs': ('Floor governs', 'Hz'),
    'step': ('What was done', ''), 'value': ('Peak', ''), 'within': ('Within its limit', ''),
    'dofs': ('Channels', ''), 'dof': ('Channel', ''), 'conditioning': ('What was done to it', ''),
    'at_rest': ('Ends at rest', ''), 'bands_judged': ('Bands judged', 'Hz'),
    'durations': ('Durations of the shocks', ''), 'mean': ('On average', ''), 'most': ('At most', ''),
    'overshoot_db': ('Over the limit', 'dB'), 'limit_channels': ('Limit channels', ''),
    'response_limits': ('Response limits and watched points', ''), 'held': ('Held as', ''),
    'whose': ('Whose data', ''), 'way': ('Way the axis was taken', ''), 'axis': ('Axis', ''),
    'control_strategy': ('Control that matches it', ''),
    'annex_e': ('Annex E', ''), 'rms': ('Rms', ''),
    'dropped_level_db': ('Level of the frames left out over that of the others', 'dB'),
    'earlier_db': ('Compressed before by', 'dB'), 'decibels': ('Size', 'dB'),
    'of_event': ('For the event', '')}
#: readings the report says elsewhere, in words of its own, and those that only a program reads
_ELSEWHERE = frozenset((
    'step', 'operation', 'record', 'channels', 'share_used', 'share_valid', 'frames',
    'frames_unmasked', 'equivalent_frames', 'repairs', 'bands_not_valid', 'notes', 'findings',
    'applied', 'levels_moved', 'notch_levels', 'carried', 'made', 'minimum_workmanship', 'records_read', 'class', 'signature',
    'digest', 'averaging_from', 'breakpoints', 'segments', 'mixed_levels', 'margin', 'realizable',
    'events_counted', 'one_record_stated_db', 'of_seconds', 'part_kept_s', 'filters', 'taper_s',
    'estimator', 'limit_over', 'ceilings', 'sha256', 'window_used', 'marks_before', 'marks', 'rigid',
    'shocks_to_run', 'tolerance_band', 'sweep',
    'covers_hz', 'backgrounds', 'stands_for', 'frames_available', 'spectrum', 'again',
    'level_db', 'source', 'service_duration_unit', 'area_added_db', 'limit_area_read',
    'band_rule', 'damage_added_db', 'damage_b', 'damage_q', 'damage_read_from', 'reads_as', 'steady_tests',
    'model_hash', 'tracked_sweep', 'sweep_reach', 'frequency_tolerance', 'drive_estimate',
    'sum_excess', 'sum_held_alike_over_annex_db', 'left_out_check', 'peaks_over_s', 'to_ends', 'takes_agreed_class', 'level_kept',
    'share_of_the_field', 'against_the_lab_test', 'waveform_mapped_hz', 'against_the_mapped_matrix',
    'mapped_tones', 'tone_width_percent', 'strongest_tones', 'expansion_allowance',
    'expansion_errors', 'expansion_maps', 'component_test'))
#: of an event a step counted, what its note does not say
_OF_EVENT = ('kurtosis', 'kurtosis_from')
#: the readings of a row that are in the unit the row says
_OF_UNIT = ('value', 'limit', 'level')
#: numbers typed with commas between them, which are no name
_NUMBERS = re.compile(r'[-\u2212+]?\d[\d.]*(?:, ?[-\u2212+]?\d[\d.]*)*')
#: a difference in decibels nobody can have made: the rounding of the sum it is of
HAIR_DB = 1e-6
_IDENTIFIER = re.compile(r'[a-z][a-z0-9]*(?:_[a-z0-9]+)*')
#: a number a statement says, outside a name in code
_A_NUMBER = re.compile(r'(?<![\w`+/.-])(-?\d+(?:\.\d+)?(?:e[-+]?\d+)?)(?![\w`+/]|\.\d)')
#: a note of one band, so that one said of many bands is one line
_OF_A_BAND = re.compile(r'(.*\S) from ([-+\d.e]+)(?: to ([-+\d.e]+))? Hz\.?')
#: what a form's label says of the number that is no number
_HINT = re.compile(r'(.+?)(?:[,;] | \()(0|-1|blank)(?: for |: |, | (?=not ))(.+?)\)?')
#: and what it says of how to fill it in, or of what a document has there
_EXAMPLE = re.compile(r' \((?:[^()]*"[^()]*|the annex: [^()]*|else [^()]*)\)')


#: the mark a finding's name, or a name in it, ends with to be told from another of the same words
#: the units two numbers of are the ends of a stretch
SPANS = ('Hz', 's')


#: a text longer than this is set out a statement to a line, and the longest name of what a
#: statement is of, both this project's own choice
LONG, OF_MOST = 240, 60

#: a value that is a word and not somebody's name for something, and the keys whose values are text
_WORD = re.compile(r'[a-z]+(?: [a-z]+)*')
_TEXTS = ('evidence', 'note', 'reason', 'words', 'why', 'reference', 'cross_terms')


#: the start of a stretch that is zero but for the rounding of the difference it was read from
_ROUNDING = re.compile(r'(?<![\w.+-])[-\u2212]?\d(?:\.\d+)?e-\d\d to (?=[\d.]+ s\b)')


class _Said(str):
    """A cell already in words, to stand as it is."""

    __slots__ = ()


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, (str, list, tuple, dict)) and not value)


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


#: a peak kept under the quantity it is of, in SI
_QUANTITIES = {'displacement': 'length', 'velocity': 'velocity', 'acceleration': 'acceleration'}


def _key(name: str) -> tuple[str, str, str]:
    """A reading's key in words, the unit it is in and the dimension a page shows in its own
    unit. A key that is a name (a channel's, a motion's) is itself."""
    if name in _WORDS:
        words, unit = _WORDS[name]
        return words, unit, ''
    if name in _QUANTITIES:
        return name.capitalize(), '', _QUANTITIES[name]
    if not _IDENTIFIER.fullmatch(name):
        return exactly(name), '', ''
    unit = dimension = ''
    for end, (its, of) in _UNITS:
        if name.endswith(end) and len(name) > len(end):
            name, unit, dimension = name.removesuffix(end), its, of
            break
    said = name.replace('_', ' ').replace('miner sum', 'Miner sum')
    said = f'PSD{said[3:]}' if said.startswith('asd ') else said
    return said[0].upper() + said[1:], unit, dimension


def _figure(value: float, digits: int) -> str:
    value = value or 0     # no zero is below zero
    if not isinstance(value, float):
        return str(value)
    said = f'{value:.{digits}g}'
    # a time of some days is read as a number, and not as a power of ten
    return f'{float(said):.0f}' if 'e+' in said and abs(value) < 1e7 else said


def plain(value: Any, digits: int = 4, dimension: str = '', span: bool = False) -> str:
    """Any value a record holds as a reader has it: numbers to so many figures, a name as itself,
    a list with commas, a mapping by its keys. `span` where two numbers are the ends of one
    stretch."""
    if isinstance(value, bool):
        return 'yes' if value else 'no'
    if value is None:
        return 'none'
    if _number(value):
        return shown.held(value, dimension) if dimension else _figure(value, digits)
    if isinstance(value, str):
        said = ' '.join(value.split())
        while '{{' in said or '}}' in said:
            said = said.replace('{{', '{ {').replace('}}', '} }')
        return (said if _NUMBERS.fullmatch(said) else exactly(said)) if said else 'blank'
    if isinstance(value, Mapping):
        if 'displacement' in value and set(value) <= set(_QUANTITIES):      # the peaks of a sweep
            return ', '.join(f'{name} {shown.peak(each, name)}' for name, each in value.items()
                             if _number(each)) or 'none'
        return ', '.join(' '.join(filter(None, (_lower(words), plain(
            each, digits, of, unit in SPANS), unit)))
                         for name, each in value.items() if not _blank(each)
                         for words, unit, of in [_key(str(name))]) or 'none'
    if isinstance(value, (list, tuple)):
        if len(value) > NUMBERS_NAMED and all(map(_number, value)):
            return (f'{count_of(len(value), "value")} from '
                    f'{low_to_high(min(value), max(value)):.{digits}g}')
        if span and len(value) == 2 and all(map(_number, value)) and value[0] <= value[1]:
            return _range(*value, digits)
        apart = '; ' if any(isinstance(each, (Mapping, list, tuple)) for each in value) else ', '
        return apart.join(plain(each, digits, dimension, span) for each in value) or 'none'
    return exactly(str(value))


def prose(text: Any) -> str:
    """What a step or a person wrote, as a sentence of the report: nothing in it is markup, and no
    brace of it is read as a value to show."""
    said = ' '.join(str(text).split())
    while '{{' in said or '}}' in said:
        said = said.replace('{{', '{ {').replace('}}', '} }')
    return literal(_ROUNDING.sub('0 to ', said))


def _range(low: float, high: float, digits: int = 4) -> str:
    """Two ends, or the one number both print as."""
    if 0.0 != abs(low) < 1e-9 * abs(high):
        low = 0.0                        # the rounding of the difference it was read from
    ends = dict.fromkeys(_figure(float(each), digits) for each in (low, high))
    return ' to '.join(ends)


def _lower(words: str) -> str:
    """Words as they stand inside a line; a name, or letters that stand for one, as they are."""
    return words if words[:1] == '`' or words[:2].isupper() or len(words) < 2 \
        else words[0].lower() + words[1:]


def _cell(value: Any) -> str:
    said = '' if value is None else str(value) if isinstance(value, (str, shown.InSI)) \
        else plain(value)
    return said.replace('|', '\\|')


def pipes(columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    """Rows of texts and numbers as a pipe table, a column of numbers to the right."""
    kept = [k for k in range(len(columns)) if any(not _blank(row[k]) for row in rows)]
    edge = ['---:' if all(row[k] is None or _number(row[k]) for row in rows) else '---'
            for k in kept]
    return '\n'.join(f'| {" | ".join(line)} |' for line in (
        [columns[k] for k in kept], edge, *([_cell(row[k]) for k in kept] for row in rows)))


def bands_merged(bands: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
    """Bands in order, those that touch as one."""
    out: list[tuple[float, float]] = []
    for low, high in sorted((min(each), max(each)) for each in bands):
        if out and low <= out[-1][1] * (1.0 + 1e-6):
            out[-1] = out[-1][0], max(out[-1][1], high)
        else:
            out.append((low, high))
    return out


def bands_said(bands: Sequence[tuple[float, float]]) -> str:
    """Bands in words: each of a few; of more, how many, their ends and the widest."""
    held = bands_merged(bands)
    if len(held) <= BANDS_NAMED:
        return f'from {"; ".join(_range(*each) for each in held)} Hz'
    widest = max(held, key=lambda each: each[1] - each[0])
    return (f'in {count_of(len(held), "band")} from {_range(held[0][0], held[-1][1])} Hz, the '
            f'widest '
            f'{_range(*widest)} Hz')


def _by_channel(notes: Iterable[str], channels: Sequence[Any]) -> list[str]:
    """Notes that say the same of one channel after another as one note of them all."""
    names = sorted((str(each) for each in channels), key=len, reverse=True)
    out: dict[str, list[str]] = {}
    for note in notes:
        of = next((name for name in names if note.startswith(f'{name} ')), None)
        if of is None:
            out.setdefault(note, [])
        else:
            out.setdefault(note[len(of) + 1:], []).append(of)
    return [note if not of else f'{of[0]} {note}' if len(of) == 1 else
            (f'{", ".join(of)}: each {note}' if len(of) <= NAMED_IN_A_LINE or len(of) < len(names)
             else f'each of the {count_of(len(names), "channel")} '
                  f'{note}') for note, of in out.items()]


def said_once(notes: Iterable[str]) -> list[str]:
    """Notes with each said once, and those of one thing in several bands as one."""
    out: dict[str, list[tuple[float, float]]] = {}
    for note in notes:
        found = _OF_A_BAND.fullmatch(note.strip())
        if found:
            # a band of one line is said by its one frequency
            out.setdefault(found[1], []).append((float(found[2]), float(found[3] or found[2])))
        elif note.strip():
            out.setdefault(note.strip(), [])
    return [f'{note} {bands_said(bands)}' if bands else note for note, bands in out.items()]


# ---- what each step read of the data -----------------------------------------------------------


def _in_words(entry: Mapping[str, Any], text: str) -> str:
    return labels.in_words(str(text), entry.get('operation'))


#: what each repair did, to a channel and with its settings (`core.screening.Repair`)
_REPAIRED = {'remove_mean': 'mean of {} removed', 'detrend': 'trend of {} removed',
             'high_pass': '{} high-pass filtered', 'align': '{} moved to line up with the others',
             'return_to_rest': 'velocity and displacement returned to zero at the end'}
#: what a repair marked and what it took a mark off, by the reason of the mark
_MARKED = {'gap': 'missing', 'spike': 'spikes', 'clipped': 'clipped'}


def _samples(runs: Any) -> int:
    return sum(int(stop) - int(first) for first, stop in runs or ())


def _apart_by(seconds: float) -> str:
    """A short time in the unit it is read in."""
    size = abs(seconds)
    return f'{_figure(size, 4)} s' if size >= 1.0 else f'{_figure(size * 1e3, 4)} ms' \
        if size >= 1e-3 or not size else f'{_figure(size * 1e6, 4)} microseconds'


def _change_said(repair: Mapping[str, Any]) -> str:
    """The most a repair changed a sample by, in the unit the page shows its quantity in. The key of
    a channel says its quantity; an older record's repair has none, and is said to have no known unit."""
    most = repair.get('largest_change')
    if not most:
        return ''
    of = str((list(repair.get('key') or ()) + ['', ''])[1] or '')
    try:
        known = bool(SI.label_text(of)) if of else False
    except UnitError:
        known = False
    return ', no sample by more than ' + (shown.held(most, of) if known else
                                          f'{_figure(float(most), 4)}, in no known unit')


def repair_said(repair: Any) -> str:
    """One repair in words: what was done to which channel, how much of it was filled or marked, and
    the most it changed. What a program keeps to do it again is in the record."""
    if not isinstance(repair, Mapping):
        return f'repair {plain(repair)}'
    kind, given = repair.get('kind'), repair.get('settings') or {}
    channel = exactly(str(repair['channel'])) if repair.get('channel') else 'the record'
    count = repair.get('samples')
    if kind == 'interpolate':
        if not count:
            return f'no gap of {channel} filled'
        places = len(repair.get('runs') or ())
        what = 'spike sample' if given.get('of') == 'spikes' else 'missing sample'
        return (f'{count_of(count, what)} of {channel} '
                + ('replaced by' if given.get('of') == 'spikes' else 'filled with')
                + (' a straight line' if places == 1 else ' straight lines')
                + (f', in {places} places' if places > 1 else '') + _change_said(repair))
    if kind == 'align' and given.get('skew_seconds') is not None:
        skew = given['skew_seconds']
        said = (f'{channel} moved {_apart_by(skew)} {"earlier" if skew >= 0 else "later"} to line '
                'up with the others')
    elif kind == 'taper' and repair.get('seconds'):
        return (f'{channel} tapered over {_apart_by(repair["seconds"])} at each end'
                + (f', {count_of(count, "sample")} in all' if count else '') + _change_said(repair))
    elif kind in _REPAIRED:
        said = _REPAIRED[kind].format(channel)
        if kind == 'high_pass' and given.get('corner'):
            said += f' at {hertz(given["corner"])}'
        if kind in ('high_pass', 'detrend') and given.get('order'):
            said += f', order {given["order"]:g}'
    else:
        # one this version does not know is told whole
        said = (f'repair {plain(kind or "not named")} of {channel}'
                + (f', {count_of(count, "sample")} changed' if count is not None else '')
                + ''.join(f', {_lower(words)} {plain(value, dimension=of)} {unit}'.rstrip()
                          for name, value in repair.items()
                          if name not in ('kind', 'channel', 'samples', 'key', 'runs',
                                          'largest_change') and not _blank(value)
                          for words, unit, of in [_key(str(name))]))
        return said + _change_said(repair)
    for reason, runs in (repair.get('marked') or {}).items():
        if many := _samples(runs):
            said += (f', {count_of(many, "sample")} '
                     + ('at its ends ' if kind == 'align' else '')
                     + f'marked {_MARKED.get(reason, reason)}')
    return said + _change_said(repair)


def _statements(entry: Mapping[str, Any]) -> list[str]:
    """What a step says of a record it read, in statements."""
    out = []
    applied = entry.get('applied') or {}
    if applied.get('weight', 1.0) != 1.0:
        out.append(f'weight {applied["weight"]:g} applied')
    if applied.get('uncertainty_db'):
        out.append(f'{applied["uncertainty_db"]:g} dB of uncertainty applied')
    if entry.get('share_used') is not None:
        out.append(f'{100.0 * entry["share_used"]:.3g} % of the record used')
    if entry.get('share_valid') is not None:
        out.append(f'{100.0 * entry["share_valid"]:.3g} % of it valid')
    if entry.get('frames') is not None:
        out.append(f'{count_of(entry["frames"], "frame")} averaged'
                   + (f' of {entry["frames_unmasked"]}'
                      if entry.get('frames_unmasked') is not None else '')
                   + (f', worth {entry["equivalent_frames"]:.3g} independent ones'
                      if entry.get('equivalent_frames') is not None else ''))
    for repair in entry.get('repairs') or ():
        out.append(repair_said(repair))
    if entry.get('repairs') is not None and not entry['repairs']:
        out.append('no repairs')
    for channel, bands in (entry.get('bands_not_valid') or {}).items():
        if bands:
            out.append(f'{exactly(channel)} not valid {bands_said(bands)}')
    if tracked := entry.get('tracked_sweep'):
        # its rate, its way and how it was read are in the step's note
        records = f' in {count_of(tracked["records"], "record")}' if tracked['records'] > 1 else ''
        out.append(f'the sweep of {exactly(tracked["channel"])}{records} read from '
                   f'{_range(tracked["read_from_s"], tracked["read_to_s"])} s, over '
                   f'{_range(*tracked["covers_hz"])} Hz; '
                   f'{100.0 * tracked["power_in_the_sweep"]:.4g} % of its power follows the '
                   f'sweep; largest peak {shown.held(tracked["largest_peak"], "acceleration")}')
    if entry.get('minimum_workmanship'):
        from ..core.mission import floor_said

        out.append(floor_said(entry['minimum_workmanship']))
    notes = [_in_words(entry, note) for note in entry.get('notes') or ()]
    # how many were pooled in it: of one alone there is nothing to say but its class
    notes = [re.sub(r'\b1 record read, (?=of class)', '', note) for note in notes]
    if len(entry.get('records_read') or ()) > 1 and not any(
            'read, of class' in note for note in notes):
        out.append(f'{count_of(len(entry["records_read"]), "record")} read')
    # `Yes` is an answer only beside what was asked
    for name, asked in (('margin', ''), ('realizable', 'can be run: ' if entry.get('operation') == CHECKS[0]
                         else 'realizable: '),
                        ('rigid', f'{RIGID_MISFIT.lower()}: '),
                        ('drive_estimate', 'cross terms from '),
                        ('sum_excess', 'the damage-weighted sum stands ')):
        if isinstance(entry.get(name), Mapping) and entry[name].get('words'):
            notes.append(asked + str(entry[name]['words']))
    return out + [prose(each).removesuffix('.') for each in said_once(
        _by_channel(notes, entry.get('channels') or ()))]


def _dimension(unit: str) -> str:
    """What a unit is of, the spectral density of an acceleration too; '' for none known."""
    return 'acceleration**2/frequency' if plain_unit(unit) == '(m/s**2)**2/Hz' else \
        dimension_of(unit) or ''


def _cell_of(name: str, value: Any, row: Mapping[str, Any]) -> tuple[Any, str]:
    """A value of a row of readings as a cell, and the unit its column says."""
    _words, unit, dimension = _key(name)
    its = row.get('unit')
    if name in _OF_UNIT and isinstance(its, str) and _number(value):
        of = _dimension(its)
        if of:
            from ..units import to_si

            return shown.InSI(float(to_si(value, plain_unit(its))), of), ''
        return value, ''
    if dimension and _number(value):
        return shown.InSI(value, dimension), f'{shown.unit(dimension)}'
    if name == 'step' and isinstance(value, str):
        return _key(value)[0], ''
    if labels.option_anywhere(value):
        return labels.option_anywhere(value), ''
    if isinstance(value, _Said):
        return str(value), ''
    if isinstance(value, str) and (name in _TEXTS or _WORD.fullmatch(value)):
        return prose(value), unit
    return value if _number(value) else None if value is None else plain(
        value, span=unit in SPANS), unit


def _tabled(title: str, first: str, rows: Sequence[tuple[Any, Mapping[str, Any]]]
            ) -> tuple[str, list[str], list[list[Any]]]:
    """Readings that each have the same members as a table: a row each, named in the `first`
    column where they have a name."""
    # who chose a value and when is under Settings, once
    names = list(dict.fromkeys(name for _of, row in rows for name in row
                               if name not in ('unit', 'chosen', 'by', 'at')))
    units: dict[str, str] = {}
    body = []
    # one unit for every row is said over its columns, and else in a column of its own
    own = {row.get('unit') for _of, row in rows}
    one = next(iter(own)) if len(own) == 1 else None
    if isinstance(one, str):
        its = shown.unit(_dimension(one)) if _dimension(one) else one
        units = {name: f'{its}' for name in _OF_UNIT if any(
            _number(row.get(name)) for _of, row in rows)}
    in_heads = bool(units)
    for of, row in rows:
        line: list[Any] = [of]
        for name in names:
            cell, unit = _cell_of(name, row.get(name), row)
            if row.get(name) is not None and unit and name not in units:
                units[name] = unit
            line.append(cell)
        its = row.get('unit')
        if isinstance(its, str) and not in_heads:
            line.append(f'{shown.unit(_dimension(its))}' if _dimension(its) else its)
        body.append(line)
    columns = [first, *(_key(name)[0] + (f' ({units[name]})' if name in units else '')
                        for name in names)]
    if not in_heads and any(isinstance(row.get('unit'), str) for _of, row in rows):
        columns.append('Unit')
        body = [line + [''] * (len(columns) - len(line)) for line in body]
    return title, columns, body


def _with(done: Mapping[str, Any]) -> str:
    """The numbers of one thing done to a waveform. The `a` and `b` of what was subtracted to end
    it at rest are the letters of its own formula, and `b` is no fatigue exponent there."""
    out = []
    for name, value in done.items():
        if name == 'step' or _blank(value):
            continue
        words, unit, of = (name, '', '') if name in ('a', 'b') else _key(str(name))
        its = prose(value) if isinstance(value, str) else plain(
            value, dimension=of, span=unit in SPANS)
        out.append(f'{_lower(words)} {its} '
                   f'{unit}'.rstrip())
    return '; '.join(out)


def _no_hair(value: Any) -> Any:
    """Decibels, or a mapping of them, with what is only rounding as zero."""
    if isinstance(value, Mapping):
        return {name: _no_hair(each) for name, each in value.items()}
    return 0.0 if isinstance(value, float) and abs(value) < HAIR_DB else value


def _readings(entry: Mapping[str, Any]
              ) -> tuple[list[str], list[tuple[str, str, list[tuple[Any, Mapping[str, Any]]]]]]:
    """What else a step read of a record: the short ones as statements, and those with a value a
    channel, an event or a stretch as (title, what its rows are, rows)."""
    said, tables = [], []
    for name, value in entry.items():
        if name in _ELSEWHERE or _blank(value) or (name == 'earlier_db' and not value):
            continue
        if isinstance(value, Mapping) and all(each is None for each in value.values()):
            continue                            # a tolerance nobody stated
        words, unit, dimension = _key(str(name))
        if unit == 'dB':
            value = _no_hair(value)
        if name == 'event' and isinstance(value, Mapping):
            value = {key: value[key] for key in _OF_EVENT if not _blank(value.get(key))}
            if not value:
                continue
        if isinstance(value, Mapping):
            if all(isinstance(each, Mapping) for each in value.values()):
                tables.append((words, 'Of', [(exactly(str(of)), each)
                                             for of, each in value.items()]))
                continue
            if len(value) > IN_A_LINE and not all(name in _WORDS for name in value) \
                    and all(_number(each) for each in value.values()):
                keys = [_key(str(of)) for of in value]
                tables.append((words, 'Of', [(
                    of, {'value': shown.InSI(each, dimension) if dimension else each})
                    for (of, _unit, _dimension), each in zip(keys, value.values(), strict=True)]))
                continue
        elif isinstance(value, (list, tuple)) and value and all(
                isinstance(each, Mapping) for each in value):
            if name == 'notches':               # a notch's levels are of acceleration, in SI
                value = [{**each, 'unit': 'm/s²'} for each in value]
            if name == 'conditioning':
                # each thing done has numbers of its own, so one column holds them
                value = [{'step': each.get('step'), 'with': _Said(_with(each))} for each in value]
            tables.append((words, '', [('', each) for each in value]))
            continue
        its = labels.option_anywhere(value) or (
            value if isinstance(value, str) and _WORD.fullmatch(value) else
            prose(value) if isinstance(value, str) and name in _TEXTS else '') or plain(value, dimension=dimension,
                                                     span=unit in SPANS)
        said.append(f'{_lower(words)} ({its}{f" {unit}" * bool(unit)})' if isinstance(value, Mapping) else
                    f'{_lower(words)} {its} {unit}'.rstrip())
    return said, tables


def _in_order(name: str) -> list[tuple[int, int | str]]:
    """A name's place among others: 2Z+ before 10Z+."""
    return [(0, int(each)) if each.isdigit() else (1, each)
            for each in re.split(r'(\d+)', name) if each]


def _ends_of(columns: Sequence[str], body: Sequence[Sequence[Any]]) -> str:
    """A table too long to read: the least and the most of each of its columns and where each is.
    The record has every row."""
    rows = []
    for k, name in enumerate(columns[1:], 1):
        held = [(line[k], line[0]) for line in body if _number(line[k])]
        if held:
            least, most = min(held, key=lambda each: each[0]), max(held, key=lambda each: each[0])
            rows.append([name, least[0], *([least[1], most[0], most[1]] if least[0] != most[0]
                                           else ['every one', most[0], 'every one'])])
    return (f'The least and the most of {count_of(len(body), "row")}; the record has every one.\n\n'
            + pipes(['Reading', 'Least', 'At', 'Most', 'At'], rows))


def _alike(said: Sequence[tuple[Sequence[str], Sequence[str]]]) -> list[str]:
    """What a step says of the channels of one record, each with (its channels, its statements):
    one said of all of them once, numbers that differ from their least to their most, and one said
    of some with the channels it is of."""
    groups: dict[tuple[str, ...], list[tuple[Sequence[str], str, list[str]]]] = {}
    for channels, statements in said:
        own: dict[tuple[str, ...], int] = {}
        for text in dict.fromkeys(statements):
            its = text
            for name in channels:
                its = re.sub(rf'(?<![\\w`]){re.escape(name)}(?![\\w+-])', '\0', its)
            parts = _A_NUMBER.split(its)
            key = tuple(parts[::2])
            # two of one channel are two things said, such as of two shocks, and stay apart
            own[key] = own.get(key, 0) + 1
            groups.setdefault((*key, f'\0{own[key]}'), []).append((channels, text, parts[1::2]))
    out = []
    for (*words, _again), found in groups.items():
        texts = list(dict.fromkeys(text for _channels, text, _numbers in found))
        named = [name for channels, _text, _numbers in found for name in channels]
        every = len(found) == len(said)
        of = '' if every or not named else (
            f' ({", ".join(map(exactly, named))})' if len(named) <= NAMED_IN_A_LINE
            else f' ({len(named)} of the '
                 f'{count_of(sum(len(each) for each, _said in said), "channel")})')
        if len(texts) == 1:
            out.append(texts[0] + of)
            continue
        ends = [each[0] if len(set(each)) == 1 else ' to '.join(
            sorted(set(each), key=float)[::len(set(each)) - 1])
            for each in zip(*(numbers for *_rest, numbers in found), strict=True)]
        line = ''.join(part for pair in zip(words, [*ends, ''], strict=True) for part in pair)
        out.append(line.replace('\0', 'each channel' if every else 'the channel') + of)
    return out


def clauses(text: str, typed: Iterable[str] = ()) -> list[str]:
    """The statements of a text a step wrote, those apart by a semicolon or a full stop outside
    code and brackets, and those that say one thing of several events or channels as one that names
    them all. What a person `typed` into it is one statement, as they wrote it."""
    out, start, depth, code = [], 0, 0, False
    kept = {k for each in typed if (at := text.find(each)) >= 0 for k in range(at, at + len(each))}
    for k, each in enumerate(text):
        if k in kept:
            continue
        if each == '`':
            code = not code
        elif not code and each in '([':
            depth += 1
        elif not code and each in ')]':
            depth = max(depth - 1, 0)
        elif not code and not depth and (
                text[k:k + 2] == '; ' or text[k:k + 2] == '. ' and text[k + 2:k + 3].isupper()
                and text[k - 1:k].islower() and text[max(k - 3, 0):k + 1] not in ('e.g.', 'i.e.')):
            out.append(text[start:k])
            start = k + 2
    out.append(text[start:].removesuffix('.'))
    return said_of_several(each.strip() for each in out if each.strip())


def said_of_several(texts: Iterable[str]) -> list[str]:
    """Statements in order, those that differ only in what they are said of, before a colon, as
    one."""
    held: dict[str, list[str]] = {}
    for each in texts:
        of, colon, said = each.partition(': ')
        named = colon and len(of) <= OF_MOST and ';' not in of
        held.setdefault(said if named else each, []).append(of if named else '')
    return [f'{", ".join(of)}: {said}' if len(of) > 1 and of[0] else
            f'{of[0]}: {said}' if of[0] else said for said, of in held.items()]


def quality_text(held: Mapping[str, Any], seen: set[str],
                 replaced: Mapping[int, str] = {}) -> str:
    """What the steps read of the data: a line to each different thing said, with the steps that
    said it and the records it is said of, then a table to each reading with a value a channel or an
    event. The tables of a step in `replaced`, which nothing issued comes from, say so."""
    # what is told as a finding is under Findings, with who accepted it
    found = tuple({f'{prose(each["title"])} (' for each in held['findings'] if each.get('title')})
    of_record: dict[tuple[int, str], list[tuple[Sequence[str], list[str]]]] = {}
    tables: dict[tuple[int, str, str], list[tuple[Any, Mapping[str, Any]]]] = {}
    names: dict[tuple[int, str, str], list[str]] = {}
    for entry in held['quality']:
        said, more = _readings(entry)
        said = [each for each in _statements(entry) + said if each not in seen
                and not each.startswith(found)]
        named = entry.get('channels') or ()
        if said:
            of_record.setdefault((entry['step'], str(entry['record'])), []).append(
                (list(map(str, named)), said))
        for title, first, rows in more:
            at = entry['step'], title, first
            tables.setdefault(at, []).extend(
                (of or (exactly(str(entry['record']))), row) for of, row in rows)
            names.setdefault(at, []).append(str(entry['record']))
    # what several records have in common is said once, of them all
    holds: dict[tuple[int, str], list[str]] = {}
    for (step, record), each_said in of_record.items():
        channels = list(dict.fromkeys(name for named, _said in each_said for name in named))
        of = ', '.join(map(exactly, channels)) if len(channels) <= NAMED_IN_A_LINE else \
            count_of(len(channels), 'channel')
        for text in _alike(each_said):
            holds.setdefault((step, text), []).append(exactly(record) + (f' ({of})' if of else ''))
    # and what several steps read alike once, of them all
    steps_of: dict[tuple[str, str], list[int]] = {}
    for (step, text), who in holds.items():
        steps_of.setdefault((', '.join(dict.fromkeys(who)), text), []).append(step)
    lines: dict[tuple[tuple[int, ...], str], list[str]] = {}
    for (named_, text), steps in steps_of.items():
        lines.setdefault((tuple(sorted(steps)), named_), []).append(text)
    out = []
    if lines:
        out.append(pipes(['Step', 'Record', 'What the step found of it'], [
            row for (steps, who), texts in sorted(lines.items(), key=lambda each: each[0][0])
            for row in _set_out(', '.join(map(str, steps)), who, said_of_several(texts))]))
    drawn: dict[tuple[str, str], list[int]] = {}
    for (step, title, first), rows in tables.items():
        several = len(set(names[step, title, first])) > 1
        rows = sorted(rows, key=lambda each: _in_order(str(each[0]))) if first else rows
        _title, columns, body = _tabled(title, first or 'Record', rows)
        if len(body) > PAIRS_LISTED:
            drawn.setdefault((title, _ends_of(columns, body)), []).append(step)
            continue
        if not first and not several:
            columns, body = columns[1:], [line[1:] for line in body]
        if first and len(body) > NAMED_IN_A_LINE and all(line[1:] == body[0][1:] for line in body):
            # many that all read the same are one thing to say
            said = '; '.join(f'{name} {_cell(value)}' for name, value
                             in zip(columns[1:], body[0][1:], strict=True))
            alike = f'The same for all {len(body)}, {body[0][0]} to {body[-1][0]}: {said}.'
            drawn.setdefault((title, alike), []).append(step)
            continue
        if body and columns:
            drawn.setdefault((title, pipes(columns, body)), []).append(step)
    for (title, text), steps in drawn.items():
        marked = list(dict.fromkeys(f'*Step {step}: a step {replaced[step]}.*'
                                    for step in steps if step in replaced))
        out.append('\n\n'.join([
            f'#### {title}, Step{"s" * (len(steps) > 1)} {", ".join(map(str, steps))}',
            *marked, text]))
    return '\n\n'.join(out)


def _set_out(step: str, who: str, texts: Sequence[str]) -> list[list[str]]:
    """What was found of a record in a row, or in a row to each statement where it is long."""
    whole = '; '.join(texts)
    if shown.length(whole) <= LONG or len(texts) < 2:
        return [[step, who, whole]]
    return [[step, who, texts[0]], *(['', '', each] for each in texts[1:])]


# ---- findings ------------------------------------------------------------------------------------


#: where a finding of no step is listed, of those that are not of a source: the last stage by its
#: check alone, since what a report is of is issued
_STAGE_SAID = {'check_issue': 'Check'}
#: what a step is that no level comes from and whose limits the sheet has a row for
MADE_LIMITS = 'that made the response limits beside this specification'


def open_by_severity(findings: Iterable[Mapping[str, Any]]) -> dict[str, list[str]]:
    """{severity: the findings nobody settled, by the name each is shown by}: what every count of
    them is made of, and what `findings_text` lists. One found of the same thing by several steps
    is one, and one the issue did not know as open, its step having been done again, is none."""
    out: dict[str, dict[str, None]] = {severity: {} for severity in SEVERITIES}
    for each in findings:
        if each['accepted'] is None and each['in_use'] is None and each.get('at_issue', True):
            out[each['severity']][_name_shown(each)] = None
    return {severity: list(names) for severity, names in out.items() if names}


def _name_shown(each: Mapping[str, Any]) -> str:
    return str(each.get('shown') or each['finding'])


def findings_text(held: Mapping[str, Any], replaced: Mapping[int, str],
                  settled: Any) -> str:
    """Each finding once: one of a single place in a line, one of several with a table of them.
    None that `open_by_severity` counts is left out: two whose places read alike are told apart
    by the rest of their names."""
    groups: dict[tuple[str, str, str], list[Mapping[str, Any]]] = {}
    for each in held['findings']:
        after = replaced.get(each['step'] or 0)
        rests = '' if after == MADE_LIMITS else ', so nothing issued rests on it'
        said = f'; of a step {after}{rests}' \
            if after and each['accepted'] is None and each['in_use'] is None else settled(each)
        if not after and not each.get('at_issue', True) and each['accepted'] is None \
                and each['in_use'] is None:
            said = '; of a step this specification does not come from, so nothing issued rests on it'
        groups.setdefault((each.get('title') or each['finding'], each['severity'], said),
                          []).append(each)
    out = []
    for (title, severity, said), found in groups.items():
        steps = sorted({each['step'] for each in found if each['step']})
        at = f'Step{"s" * (len(steps) > 1)} {", ".join(map(str, steps))}' \
            if steps else _STAGE_SAID.get(found[0].get('stage', ''), 'Sources')
        effects = list(dict.fromkeys(each['effect'] for each in found if each['effect']))
        # the same found by several steps is one place
        of_steps: dict[tuple[str, ...], dict[str, None]] = {}
        named: dict[tuple[str, ...], dict[str, None]] = {}
        cells = []
        for each in found:
            cells.append((
                *(plain(each[key]) if each.get(key) else '' for key in ('of_record', 'of_channel')),
                each.get('amount', ''),
                bands_said(each['bands']) if each.get('bands') else '',
                prose(each['effect']) if len(effects) > 1 else ''))
            named.setdefault(cells[-1], {})[_name_shown(each)] = None
        for each, row in zip(found, cells, strict=True):
            if len(named[row]) > 1:
                row = (*row[:-1], '. '.join(filter(None, (
                    row[-1].rstrip('. '), _beyond(title, _name_shown(each))))))
            of_steps.setdefault(row, {})[str(each['step'] or '')] = None
        name = (found[0].get('shown') or found[0]['finding']) if len(of_steps) == 1 else title
        # the name of a finding that has no size ends with what it does
        effect = f': {prose(effects[0]).removesuffix(".")}' \
            if len(effects) == 1 and effects[0].rstrip('. ') not in name else ''
        name = prose(unmarked(name))
        line = (f'- {at}, {SEVERITIES[severity].lower()}: {name}'
                + (f', in '
                   f'{count_of(len(of_steps), "place")}' if len(of_steps) > 1 else '') + effect + said)
        if len(of_steps) > 1:
            line += '\n\n' + pipes(['Step', 'Record', 'Channel', 'Measured', 'Where',
                                    'What it does'],
                                   [(', '.join(its), *row) for row, its in of_steps.items()])
        out.append(line)
    return '\n\n'.join(out) if any('\n' in each for each in out) else '\n'.join(out)


def _beyond(title: str, name: str) -> str:
    """What the name of a finding says past its title and the record and channel it is of."""
    return prose(re.sub(r'^ \(.+?\)(?=: |, at |$)', '', unmarked(name).removeprefix(title)
                        ).removeprefix(': ').removeprefix(', '))


# ---- settings ------------------------------------------------------------------------------------


def setting_said(operation: str | None, name: str, value: Any) -> tuple[str, str]:
    """A setting's label and its value as a table has them: an option by its label, a number with
    its unit, and a number that stands for none in the words the form has for it."""
    label = labels.setting(operation, name)
    if label is None:
        words, unit, dimension = _key(name)
        return words, f'{plain(value, 6, dimension, unit in SPANS)} {unit}'.rstrip()
    label = _EXAMPLE.sub('', label)
    hint = _HINT.fullmatch(label)
    if hint:
        label = hint[1]
        if value == {'0': 0, '-1': -1, 'blank': ''}[hint[2]] and not isinstance(value, bool):
            return label, hint[3]
    option = labels.option(operation, value, name)
    if option is not None:
        return label, option
    unit, dimension = labels.unit_of(operation, name)
    if dimension and _number(value):
        return label, shown.held(value, dimension)
    if isinstance(value, str) and '\n' in value.strip():
        # one to a line, as the form had them
        value = [each.strip() for each in value.splitlines() if each.strip()]
    numbers = _number(value) or (isinstance(value, (list, tuple)) and value
                                 and all(map(_number, value)))
    if isinstance(value, str) and (its := prose(value)) != (held := shown.readings(its)):
        return label, held              # a level typed with its unit
    said = plain(value, 6, span=unit in SPANS)
    return label, f'{said} {unit}' if unit and numbers else said


def _numbered(held: Mapping[str, Any], step: int, typed: str) -> str:
    """The findings a setting names by their numbers, each with what it is of: '1: spikes'. The
    numbers are those of what the step says it settled."""
    found = [each for entry in held['quality'] if entry['step'] == step
             for each in entry.get('findings') or ()]
    numbers = [each for each in re.split(r'[\s,]+', typed) if each]
    if not all(each.isdigit() and 1 <= int(each) <= len(found) for each in numbers):
        return typed
    named = {each: SpecifyFinding.from_dict({'record_name': '', **found[int(each) - 1]}).title
             for each in numbers}
    return '; '.join(f'{each}: {_lower(title)}' for each, title in named.items())


def settings_text(held: Mapping[str, Any], replaced: Mapping[int, str], who: Any, read: Any,
                  operation: Any, when: Any) -> str:
    """Every setting that was read, a row each under its step, with who set it. What a person
    nobody named set is said once, over the table."""
    rows: list[list[str]] = []
    blank = 0

    def add(of: str, lines: Sequence[tuple[str, str, str, str]]) -> None:
        for k, line in enumerate(lines):
            rows.append([of if not k else '', *line])

    stated: dict[str, list[tuple[str, str, str, str]]] = {}
    for each in held['environment_choices']:
        of, name = labels.stated(each['param'])
        if _blank(each['value']):
            blank += 1
            continue
        by, at = ('default', '') if each['by'] == 'default' else (who(each), when(each['at']))
        stated.setdefault(each['of'], []).append((*setting_said(of, name, each['value']), by, at))
    for of, lines in stated.items():
        add(of, lines)
    chosen = {(each['step'], each['param']): each for each in (*held['choices'], *held['defaults'])}
    presets: dict[tuple[int, str], str] = {}
    for each in held['presets']:
        for name in each.get('sets') or {}:
            if str(each['name']).endswith(", this project's own") and chosen.get(
                    (each['step'], name), {}).get('by', 'default') != 'default':
                continue        # a rule of the project's own fills in only what nobody set
            # as words where it is the program's, as code where a person may have named it
            its = str(each['name'])
            presets[each['step'], name] = each.get('label') or labels.option(
                each['operation'], its) or (prose if each.get('reference') or its.endswith(
                    ", this project's own") else plain)(its)
    for step in sorted((step for stage in STAGES for step in held['stages'][stage]),
                       key=lambda each: each['step']):
        if step['step'] in replaced:
            continue
        used, lines = read(step), []
        for name, value in used.items():
            asked = labels.param_of(step['operation'], name)
            if asked is not None and asked.unasked(held['title']['kind'], value):
                continue
            if _blank(value) or name == 'quiet_from_s' and not used.get('quiet_to_s'):
                blank += 1      # a stretch that ends at 0 is none, which its end says
                continue
            each = chosen[step['step'], name]
            # a record is picked from those there are, and nothing gives it as a usual value
            by = who(each) if each['by'] != 'default' else (
                'offered by the app' if value in step['read'] else 'default')
            preset = presets.get((step['step'], name))
            of, said = setting_said(step['operation'], name, value)
            if name == 'findings':
                said = _numbered(held, step['step'], said)
            lines.append((of, said,
                          by, f'from {preset}' if preset else ''))
        add(f'Step {step["step"]}, {operation(step["operation"])}', lines)
    if not rows:
        return ''
    people = [row[3] for row in rows if row[3] not in ('default', 'offered by the app')]
    usual = max(sorted(set(people)), key=people.count, default='')
    note = []
    if people.count(usual) > 2:
        note.append(f'Where the last column names nobody, set by {usual}')
        rows = [[*row[:3], '' if row[3] == usual else row[3], row[4]] for row in rows]
    if blank:
        note.append(f'{count_of(blank, "setting")} left blank not listed')
    return ((f'{". ".join(note)}.\n\n') if note else '') + pipes(
        ['Of', 'Setting', 'Value', 'Set by'],
        [[*row[:3], ', '.join(filter(None, row[3:]))] for row in rows])
