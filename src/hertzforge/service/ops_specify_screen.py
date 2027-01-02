"""The Screen and Reduce stages of the Specify workspace: the checks on measured records, what
is done about each thing found, and the spectra the later stages read.

Screen Data makes a copy of each record on its true time, '<record> Screened', which holds its
mask and its findings (`core.screen_record`), and leaves the record itself alone. Apply Action
works on that copy. Screening the record again keeps what a person stated and decided about it, whoever
asks, and an agent's screen keeps what a person's found; a person starts it afresh. Reduce Data averages over what the mask leaves and says in the step's quality how much
that was.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any

import numpy as np

from hertzforge.core import screen_record as kept
from hertzforge.core.averaging import Averaging
from hertzforge.core.data import TimeHistory
from hertzforge.core.derivation import (
    DerivationRecord,
    being_replayed,
    made_from,
    sources_left,
)
from hertzforge.core.environment import KINDS, Environment, content_hash
from hertzforge.core.fatigue import Q_RANGE
from hertzforge.core.kurtosis import frame_kurtosis
from hertzforge.core.memory import gigabytes, refuse_over
from hertzforge.core.ranges import digits, hertz, lasting, low_to_high
from hertzforge.core.screen_cautions import cautioned
from hertzforge.core.screening import (
    DRIFT_UNKNOWN,
    FILL_SAMPLES,
    KURTOSIS_SAMPLES,
    LEAST_FRAMES,
    LEVEL_HOLDS,
    LOUDER_LEFT_OUT,
    SKEW_UNKNOWN,
    TREND_ORDER,
    Repair,
    Repaired,
    SharedSignal,
    align,
    check_averages,
    check_fill,
    check_losses,
    check_spikes,
    fill_gap,
    finite_mask,
    high_pass,
    highest_psd,
    lines_drawn,
    masked_cpsds,
    masked_psds,
    memory_to_average,
    memory_to_screen,
    remove_trend,
    replace_spikes,
    scatter_said,
    screen,
    short_gaps,
    told_apart,
    too_large,
    with_repair,
)
from hertzforge.core.shock_environment import (
    highest_high_pass,
    memory_to_reduce,
    reduce_event,
    salvage,
)
from hertzforge.core.specify_findings import (
    ACTIONS,
    OF_THE_DATA,
    SpecifyFinding,
    as_one,
    first_few,
    plain,
    severity_of,
    sized,
    ways_out,
)
from hertzforge.core.srs import DEFAULT_Q
from hertzforge.core.stored_rows import SHARED_FROM_BYTES, StoredRows, rows_of, samples
from hertzforge.core.time_mask import TimeMask, on_time_grid, runs_of
from hertzforge.core.wording import agreeing, joined, unmarked
from hertzforge.core.wording import counted as count_of
from hertzforge.units import pretty_unit

from . import acting, typed_units
from . import views as v
from .by_rules import by_rules
from .descriptors import Column, Operation, Option, Param, Resolved
from .made_names import after
from .op_progress import Passed
from .ops_environment import INSIDE, _edited, chosen_by, label_words, step_of
from .ops_geometry import id_runs_text
from .ops_specify import listed_sources
from .parsing import in_order, parse_id_runs
from .protocol import ProtocolError, bad_request, core_refusals, of_param, refused
from .redo import asked_again, doing_again, in_place_of
from .unused_params import unused
from .waterfalls import axes
from .whole_steps import all_whole

SCREEN, APPLY, REDUCE = ('project.screen_data', 'project.apply_finding_action',
                         'project.reduce_data')

#: what a record is read as: the checks to run on it (`core.screening.SIGNALS`)
SIGNALS = {'random': 'random', 'tones': 'periodic', 'shock': 'transient',
           'pyroshock': 'transient',
           # its level and its frequency move, so nothing that assumes a steady level is read
           'sweep': 'transient',
           # played again sample for sample, so nothing is averaged over it
           'waveform': 'waveform'}
#: the settings of a screen a person states about a record, in words
STATED = {'signal': 'what it is read as', 'lowest_hz': 'the lowest frequency',
          'highest_hz': 'the highest frequency', 'quiet_from_s': 'the start of the quiet stretch',
          'quiet_to_s': 'the end of the quiet stretch', 'full_scale': 'the range',
          'interval_s': 'the sample interval', 'shared': 'the channels with one signal'}
SIGNAL_LABELS = {'random': 'Random', 'tones': 'Tones', 'shock': 'Shock', 'pyroshock': 'Pyroshock',
                 'sweep': 'Swept sine', 'waveform': 'Waveform to replicate'}

#: the frame a record with no averaging of its own is given, in seconds, and the shortest one
#: suggested, in samples. This project's own
FRAME_S, SHORTEST_FRAME = 1.0, 16
#: sub-frames to a stretch of a maximax spectrum, half overlapped. This project's own
SUB_FRAMES = 8
#: channels up to which the cross terms are kept without being asked for. This project's own
MATRIX_CHANNELS = 16
#: the share of a record that is data below which leaving it out is suggested. This project's own
LEAST_VALID = 0.5
#: curves and plots one answer draws
MOST_CURVES, MOST_PLOTS = 24, 6

ACTION_LABELS = {
    'mask': 'Mask', 'interpolate': 'Repair: Straight Line', 'remove_mean': 'Remove Mean',
    'detrend': 'Detrend', 'high_pass': 'High-Pass', 'align': 'Align', 'keep': 'Leave',
    'reject_channel': 'Leave Out Channel', 'reject_record': 'Leave Out Record',
    'limit_band': 'Limit Band', 'maximax': 'Maximax', 'overlap': 'Overlap Frames',
    'shorten_frames': 'Shorten Frames', 'drop_channel': 'Leave Out Costliest Channel',
    'drop_cross_terms': 'Drop Cross Terms', 'name_another_pair': 'Name Another Pair', 'split': 'Split', 'state_interval': 'State Interval'}
#: what a finding can propose that is done elsewhere, and where
ELSEWHERE = {
    'name_another_pair': 'screen the record again with another pair under Channels with one signal',
    'split': 'cut each steady stretch out with Truncate and add it to an event of its own',
    'state_interval': 'screen the record again with its sample interval stated'}

#: the findings of the samples a record has left, made again once its gaps are filled; the others
#: say what the mask holds, and stand as long as it does
OF_WHAT_IS_LEFT = ('level_outlier', 'offset', 'trend', 'spike', 'kurtosis', 'unsteady',
                   'few_averages', 'not_checked')
#: and those of the time between two channels, where no channel was moved
TIMING = ('skew', 'drift', 'skew_not_determined', 'drift_not_determined')

#: the findings that say a size could not be told, which no blank stands for
NOT_DETERMINED = ('skew_not_determined', 'drift_not_determined')


# ---- which records --------------------------------------------------------------------------


def _kind(project: Any, name: str) -> str:
    from . import projects

    return projects.kind_of(project[name])


def _event(project: Any, derivation: str) -> dict[str, Any] | None:
    """The event a derivation is of, None where the project has it no more."""
    if not derivation:
        return None
    record = project[derivation]
    life = project.get(record.aliases.get(record.environment, record.environment))
    if not isinstance(life, Environment):
        return None
    return next((each for each in life.events if each['name'] == record.event), None)


def _screened_as(project: Any, derivation: str) -> dict[str, str]:
    """{record: the screened copy of it this derivation made last}."""
    if not derivation:
        return {}
    return {here['name']: there['name'] for step in project[derivation].steps
            if step['operation'] == SCREEN and not step.get('by_hand')
            for here, there in zip(step['reads'], step['produced'], strict=True)
            if there['name'] in project}


def _sources_of(project: Any, derivation: str, names: Sequence[str]
                ) -> tuple[list[str], list[str]]:
    """The records to screen for those named, and a note of each that was a screened copy this
    derivation made: its source is screened again, since a copy screened as a record would carry
    its own repairs as data. A replay reads what the step read."""
    made = {} if being_replayed() is not None else {
        there['name']: here['name'] for step in (project[derivation].steps if derivation else ())
        if step['operation'] == SCREEN and not step.get('by_hand')
        for here, there in zip(step['reads'], step['produced'], strict=True)}
    out, notes = [], []
    for name in names:
        root = name
        while made.get(root, root) != root:
            root = made[root]
        if root != name:
            if root not in project:
                raise refused(f'{name} is what screening {root} gave, and {root} is not in the '
                              'project to be screened again')
            notes.append(f'{name} is what screening {root} gave, so {root} was screened again.')
        out.append(root)
    return list(dict.fromkeys(out)), notes


def _named(project: Any, params: Mapping[str, Any], screened: bool) -> tuple[list[str], list[str]]:
    """The time histories an operation is to read, and a note for each source of the event it
    cannot. Those named, or with none named every one of the derivation's event; `screened`
    takes the screened copy of a source in place of it."""
    more = [name.strip() for name in params['more'].split('\n') if name.strip()]
    if params['source']:
        names = [params['source'], *more]
    elif more:
        raise bad_request('name the first record, or none for every source of the event',
                          of_param('source'))
    else:
        event = _event(project, params['derivation'])
        if event is None:
            raise refused('name a time history, or the derivation whose event\'s sources are '
                          'to be read', detail=of_param('source', 'derivation'))
        held = [source['object'] for source in event['sources']]
        copies = _screened_as(project, params['derivation']) if screened else {}
        names = [copies.get(name, name) for name in held if name in project
                 and _kind(project, name) == 'time_history']
        notes = [f'{name} is not in the project.' if name not in project else
                 f'{name} is not a time history, so there are no samples to check or to average.'
                 for name in held if copies.get(name, name) not in names]
        if not names:
            raise refused(f'{event["name"]} has no time history among its sources')
        return names, notes
    for name in names:
        if name not in project:
            raise refused(f'the project has no object {name!r}')
        if _kind(project, name) != 'time_history':
            raise refused(f'{name} is not a time history')
    if len(set(names)) != len(names):
        raise refused('a record is named twice')
    return names, []


def _settled(params: Resolved, names: Sequence[str], **values: Any) -> Resolved:
    """The params with the records and the settings that a blank stood for, so that the step
    says what was read and a replay, which has no event, reads the same."""
    return params.with_values({**params, 'source': names[0], 'more': '\n'.join(names[1:]),
                               **values})


def _signal(project: Any, params: Mapping[str, Any]) -> str:
    if params['signal']:
        return params['signal']
    event = _event(project, params['derivation'])
    return {'shock': 'shock', 'sine': 'sweep', 'replication': 'waveform'}.get('' if event is None else event['kind'], 'random')


def _fact(label: str, value: str, status: Any = 'info') -> dict[str, Any]:
    return v.row(label, value, None, status)


# ---- screening ------------------------------------------------------------------------------


def _narrowed(finding: SpecifyFinding, signal: str) -> SpecifyFinding:
    """A finding with no action a pyroshock may not be given: of the repairs it takes a
    high-pass alone, since any other can hide that the record is not valid."""
    if signal != 'pyroshock':
        return finding
    never = ('interpolate', 'remove_mean', 'detrend')
    if finding.default_action in never:                       # no check proposes one of these
        finding = replace(finding, default_action='review', person_only=True)
    return replace(finding, actions=tuple(a for a in finding.actions if a not in never))


#: what a person may ask for in place of a record too large to read
LESS = 'Take fewer channels, a shorter span or a lower sample rate'


def _held_whole(history: TimeHistory, name: str) -> list[str]:
    """The note on a long record that is in memory whole, which reading it in blocks does not
    make smaller."""
    held = history.stored
    if not isinstance(held, np.ndarray) or held.nbytes < SHARED_FROM_BYTES:
        return []
    return [(f'{name} is held whole in memory, {gigabytes(held.nbytes)}: it was made in this '
            'session, or its file\'s reader cannot read a part of it. A long record in a saved '
            'project is read from the file in blocks once the project is opened again')]


def screen_record(history: TimeHistory, name: str, signal: str, *, highest: float = 0.0,
                  tests: int | None = None, lowest: float = 0.0, quiet: tuple[float, float] | None = None,
                  full_scale: float = 0.0, interval: float = 0.0,
                  shared: Sequence[tuple[int, int]] = (),
                  progress: Callable[[int, int], None] | None = None
                  ) -> tuple[TimeHistory, dict[str, Any]]:
    """One record on its true time with what `core.screening.screen` found in it, and that
    (`core.screen_record`)."""
    history = kept.without_screen(history)
    known = None
    if interval > 0.0:
        count = len(history.abscissa)
        lasts = float(history.abscissa[-1] - history.abscissa[0])
        if lasts > 0.0 and interval > 2.0 * lasts / max(count - 1, 1):
            raise refused(f'{name} has {count:,} samples in {digits(lasts)} s, and so many do '
                          f'not fit at a sample interval of {digits(interval)} s: state the '
                          'interval the recorder sampled at, in seconds',
                          detail=of_param('interval_s'))
        history, known = on_time_grid(history, sample_interval=interval)
    if full_scale > 0.0 and len(set(history.ordinate_dim)) > 1:
        raise refused(f'{name} holds channels of several quantities, and one range does not '
                      'hold for them all')
    said = screen(history, signal=SIGNALS[signal], names=[name],
                  full_scales=[full_scale] if full_scale > 0.0 else None,
                  quiet=None if quiet is None else [quiet],
                  masks=None if known is None else [known],
                  shared=[SharedSignal((0, a), (0, b)) for a, b in shared],
                  lowest_frequency=lowest if lowest > 0.0 else None, tests=tests,
                  progress=progress)
    placed, mask, used = said.records[0], said.masks[0], said.averagings[0]
    findings = _as_held(said.findings, placed, mask, signal, tests)
    rate = None if mask is None else mask.sample_rate
    if rate is not None and highest > rate / 5.0:
        raise refused(f'a shock response spectrum of {name} is read to a fifth of its sample '
                      f'rate, {hertz(rate / 5.0)}, not {hertz(highest)}')
    held = {'signal': signal, 'findings': findings, 'repairs': [], 'dropped': [],
            'mask': None if mask is None else mask.as_dict(),
            'bands': plain(said.bands[0]),
            'averaging': None if used is None else plain(
                {f: getattr(used, f) for f in used.__dataclass_fields__}),
            'averaging_from': said.averaging_from[0], 'skipped': list(said.skipped),
            # what the checks were made with, to make them again once its gaps are filled
            'asked': {'tests': tests, 'lowest': lowest, 'full_scale': full_scale,
                      'quiet': None if quiet is None else list(quiet),
                      'shared': [list(pair) for pair in shared]},
            # a shock is read to a tenth of its rate unless told otherwise
            'highest': highest if highest > 0.0 or rate is None else rate / 10.0}
    return kept.with_screen(placed, held), held


def _as_held(found: Sequence[SpecifyFinding], history: TimeHistory, mask: TimeMask | None,
             signal: str, tests: int | None) -> list[dict[str, Any]]:
    """Findings as a screen keeps them, a spike with every sample of it past the limit it was
    found at."""
    marks = (check_spikes(history, mask, tests=tests).mask
             if any(each.kind == 'spike' for each in found) else None)
    return [kept.finding_as_held(_narrowed(each, signal), **(
        {'runs': [[r.first, r.stop] for r in marks.runs(each.channel)]}
        if each.kind == 'spike' else {})) for each in found]


def _quiet_stretch(params: Mapping[str, Any], records: Mapping[str, TimeHistory]
                   ) -> tuple[float, float] | None:
    """The quiet stretch typed, None where neither end was. Half of one is refused, and so is
    one outside a record it is to be read in."""
    first, stop = params['quiet_from_s'], params['quiet_to_s']
    if not first and not stop:
        return None
    if not stop:
        raise bad_request(f'Quiet from is {first:g} s and Quiet to is not given: type the time '
                          'the quiet stretch ends, or leave both at 0', of_param('quiet_to_s'))
    if not stop > first:
        raise bad_request(f'the quiet stretch ends after it begins, and {first:g} to {stop:g} s '
                          'does not: type Quiet to above Quiet from',
                          of_param('quiet_to_s', 'quiet_from_s'))
    for name, history in records.items():
        begins, ends = float(history.abscissa[0]), float(history.abscissa[-1])
        # to the sample after the last, which is where a stretch to the end stops
        step = (ends - begins) / max(history.abscissa.size - 1, 1)
        if first < begins - step or stop > ends + 2.0 * step:
            raise bad_request(f'the quiet stretch, {first:g} to {stop:g} s, is not inside {name}, '
                              f'which runs from {begins:g} to {ends:g} s')
    return first, stop


def _extent(history: TimeHistory) -> str:
    """How large a record is, in words."""
    return (f'{count_of(history.num_records, "channel")} of '
            f'{count_of(len(history.abscissa), "sample")}')


def _held_elsewhere(project: Any, name: str, derivation: str) -> str:
    """Another derivation that names this object, or this one where it is issued; ''."""
    return next((each for each, obj in project.items() if isinstance(obj, DerivationRecord)
                 and (each != derivation or obj.frozen)
                 and any(entry['name'] == name for step in obj.steps
                         for entry in (*step['reads'], *step['produced']))), '')


def _put(project: Any, source: str, made: TimeHistory, derivation: str) -> str:
    """Add a screened copy, or put it in place of the one there is. A copy that another
    derivation read stays as it was read, and a new one is made beside it."""
    base = after(source, 'Screened')
    for name in [each for each in project if each == base or each.startswith(f'{base} (')]:
        if kept.screen_of(project[name]) is not None \
                and not _held_elsewhere(project, name, derivation):
            project.check_not_issued(name)
            project._carry_label(made, [source])
            project[name] = made
            return name
    return project._derive(source, made, base)


def _judged(name: str, held: Mapping[str, Any], label: str | None,
            channels: Sequence[str]) -> dict[str, Any]:
    """A step's quality entry of a screened record."""
    mask = kept.mask_of(held)
    out = kept.channels_out(held)
    used = [k for k in range(len(channels)) if k not in out]
    notes = [f'{kept.finding_of(each).describe()} '
             f'{"Chosen" if each["action"] else "Default"}: {ACTIONS[kept.stands(each)]}'
             for _number, each in kept.in_force(held)]
    notes += [f'Not checked: {said}' for said in held['skipped']]
    if kept.left_out(held):
        notes.insert(0, 'The record is left out.')
    return {'record': name, 'channels': [channels[k] for k in used],
            'share_valid': None if mask is None or not used
            else mask.take(used).share_valid(),
            'repairs': plain(held['repairs']), 'bands_not_valid': {
                channels[k]: spans for k, spans in kept.bands_of(held).items()},
            'notes': notes, 'source': label}


def _labels(history: TimeHistory) -> list[str]:
    return [history.record_label(k) for k in range(history.num_records)]


def _state(each: Mapping[str, Any]) -> str:
    """Where a finding stands, in words; a settled one's size is said beside it."""
    return ('Settled: under its limit without the masked samples' if each.get('settled') else
            'Chosen: ' + _action(each['action']) if each['action'] else
            'A person chooses' if each['person_only'] else
            'Proposed, not applied' if each['default_action'] in kept.TO_APPLY else
            'In force')


def _sizes(alike: Sequence[tuple[Mapping[str, Any], SpecifyFinding]]) -> str:
    """The size of findings that are otherwise the same, the least to the greatest."""
    first = alike[0][1]
    measured = [finding.measured for _each, finding in alike if finding.measured is not None]
    size = '' if not measured else ' '.join(filter(None, (
        str(low_to_high(*(sized(each, first.unit) for each in (min(measured), max(measured))))),
        pretty_unit(first.unit or ''),
        first.measure)))
    left = [each['settled']['kurtosis'] for each, _finding in alike if each.get('settled')]
    if first.limit is not None:
        size += f' (limit {sized(first.limit, first.unit)})'
    return size + (f', {low_to_high(min(left), max(left)):.4g} without the masked samples'
                   if left else '')


def _places(alike: Sequence[tuple[Mapping[str, Any], SpecifyFinding]]) -> str:
    """Where findings that are otherwise the same are: the first three, and how many more."""
    times = dict.fromkeys(f'{low_to_high(*map(digits, each))} s' for _held, finding in alike
                          for each in finding.times)
    bands = dict.fromkeys(hertz(*each) for _held, finding in alike
                          for each in finding.bands)
    # a finding lists no more than `MOST_LISTED` of its times, and counts them all
    count = max(len(times), *(finding.times_found for _held, finding in alike)) + len(bands)
    shown = [*list(times)[:3], *list(bands)[:3]]
    said = '; '.join(shown)
    if count == len(shown):
        return said
    noun = 'gap' if alike[0][1].kind in ('gap', 'missing') else 'band' if not times else 'place'
    return f'{count_of(count, noun)}; the first {len(shown)} shown: {said}'


#: how many channels a row of findings gives the places of, each by itself; this project's own
PLACES_OF = 8


def _places_apart(alike: Sequence[tuple[Mapping[str, Any], SpecifyFinding]]) -> str:
    """`_places`, of each channel by itself where they are not the same for all: a count of one is
    not said beside the places of another."""
    of: dict[str, list[tuple[Mapping[str, Any], SpecifyFinding]]] = {}
    for held, finding in alike:
        of.setdefault(finding.channel_name, []).append((held, finding))
    said: dict[str, list[str]] = {}
    for name, theirs in of.items():
        said.setdefault(_places(theirs), []).append(name)
    if len(said) < 2:
        return _places(alike)
    parts = [f'{first_few(names)}: {places or "no place"}' for places, names in said.items()]
    more = sum(len(names) for names in list(said.values())[PLACES_OF:])
    return '; '.join(parts[:PLACES_OF]) + (f'; and {count_of(more, "channel")} more' if more else '')


def _found_rows(held: Mapping[str, Any]) -> list[list[str]]:
    """A row for each finding of a screened record, and one for those that differ in no more than
    their channel, size and place: its size, what stands for it, what may be chosen, and how many
    it is of. The first cell has their numbers, as Apply Action takes them."""
    alike: dict[tuple[Any, ...], list[int]] = {}
    said = {k: (each, kept.finding_of(each)) for k, each in kept.in_force(held)}
    for k, (each, finding) in said.items():
        alike.setdefault((finding.kind, finding.title, finding.unit, finding.measure,
                          finding.limit, finding.default_action, tuple(finding.actions),
                          _state(each), finding.effect, each.get('still') or ''), []).append(k)
    rows = []
    for of in alike.values():
        (each, finding), several = said[of[0]], [said[k] for k in of]
        channels = [name for _each, one in several for name in one.channel_name.split(', ') if name]
        rows.append([id_runs_text(of), finding.title,
                     first_few(list(dict.fromkeys(channels))),
                     _sizes(several) or (
                         'Not determined' if finding.kind in NOT_DETERMINED else ''),
                     _places_apart(several),
                     _action(finding.default_action),
                     # a person accepts it by name instead, which says who left it
                     ', '.join(_action(a) for a in finding.actions
                               if a != 'keep' or acting.agent() is not None), _state(each),
                     joined((finding.effect, each.get('still') or '')), str(len(of))])
    return rows


_FOUND = ('Finding', 'What', 'Channel', 'Measured', 'Where', 'Default action', 'Also allowed',
          'State', 'Effect', 'Times found')


def _found(name: str, held: Mapping[str, Any]) -> dict[str, Any]:
    """The table of a screened record's findings (`_found_rows`)."""
    return v.table(f'Found in {name}', _FOUND, _found_rows(held))


def _said_of_several(screened: Sequence[tuple[str, Mapping[str, Any], str | None]]) -> list[dict]:
    """What screening several records made: a table of the records, those that read alike in one
    row with how many they are, and one of what was found."""
    alike: dict[tuple[str, ...], list[str]] = {}
    found: dict[tuple[str, ...], list[str]] = {}
    unread: dict[str, list[str]] = {}
    for name, held, label in screened:
        mask = kept.mask_of(held)
        alike.setdefault((SIGNAL_LABELS[held['signal']], label_words(label),
                          'Not known' if mask is None else f'{100.0 * mask.share_valid():.4g}',
                          str(len(kept.in_force(held))), str(len(kept.waiting(held))),
                          kept.left_out(held)), []).append(name)
        for row in _found_rows(held):
            found.setdefault(tuple(row), []).append(name)
        for each in held['skipped']:
            unread.setdefault(each, []).append(name)
    views = [v.table('Screened', ('Record', 'Read as', 'Data', 'Valid in every channel [%]',
                                  'Findings', 'Waiting for an answer', 'Left out', 'Records'),
                     [[first_few(names, 'records'), *facts, str(len(names))]
                      for facts, names in alike.items()])]
    if found:
        views.append(v.table('Found', ('Record', *_FOUND), [
            [first_few(names, 'records'), *row[:-1], str(int(row[-1]) * len(names))]
            for row, names in found.items()]))
    if unread:
        views.append(v.reading('Not checked', v.notes(
            [f'{each} ({first_few(names, "records")})' for each, names in unread.items()])))
    return views


#: how many spans of time a record's plot marks: each finding lists its first few, and a record of
#: many channels has many findings
MOST_MARKED = 200


def finding_regions(history: TimeHistory, records: Sequence[int] = ()) -> tuple[list[dict], str]:
    """What draws a screened record's findings on its plot: a segment for each span of time one was
    found in, in seconds, named for the finding and its channel, on a caption row of its kind's own;
    and a note where not all are drawn. `records` keeps those of the channels picked, from 0, with
    what is of every channel. A finding that waits for an answer is marked as a warning."""
    held = kept.screen_of(history)
    if held is None:
        return [], ''
    waits = {number for number, _finding, _said in kept.waiting(held)}
    levels: dict[str, int] = {}
    spans = []
    for number, each in kept.in_force(held):
        finding = kept.finding_of(each)
        if records and finding.channels and not set(finding.channels) & set(records):
            continue
        label = ', '.join(filter(None, (finding.title, first_few(
            [name for name in finding.channel_name.split(', ') if name]))))
        for low, high in finding.times:
            spans.append((low, high, label, finding.title, number in waits))
    out = [v.region(low, high, 'segment', label, level=levels.setdefault(title, len(levels)),
                    status='warn' if waiting else 'info')
           for low, high, label, title, waiting in spans[:MOST_MARKED]]
    return out, '' if len(spans) <= MOST_MARKED else (
        f'the first {MOST_MARKED} of {count_of(len(spans), "place")} found by its screening are '
        f'marked')


def _action(action: str) -> str:
    return ACTION_LABELS.get(action, action.replace('_', ' ').capitalize())


def _said_of_screen(name: str, held: Mapping[str, Any], label: str | None) -> list[dict]:
    mask = kept.mask_of(held)
    why = kept.left_out(held)
    waits = len(kept.waiting(held))
    rows = [_fact('Read as', SIGNAL_LABELS[held['signal']]),
            _fact('Data', label_words(label)),
            _fact('Valid in every channel', 'Not known' if mask is None
                  else f'{100.0 * mask.share_valid():.4g} %'),
            _fact('Findings', str(len(kept.in_force(held)))),
            _fact('Waiting for an answer', str(waits), 'warn' if waits else 'info')]
    if why:
        rows.append(_fact('Left out', why, 'warn'))
    rows += v.notes([f'Not checked: {each}' for each in held['skipped']])
    return [v.reading(name, rows), _found(name, held)]


#: how the title of the table of what the checks of a filled record read begins
_READ = 'Kurtosis and steady level of '


def _read_filled(name: str, history: TimeHistory, readings: Sequence[Mapping[str, Any]]
                 ) -> list[dict]:
    """The kurtosis and the steadiness read of each channel of a record as it was filled, against
    their limits: a check that finds nothing says no number of its own."""
    of: dict[int, dict[str, Any]] = {}
    for each in readings:
        of.setdefault(each['channel'], {}).update(each)
    names, rows = _labels(history), []
    for channel, read in sorted(of.items()):
        over = [words for words, key in (('Kurtosis', 'kurtosis'), ('Steady level', 'steady'))
                if key in read and read[key] > read[f'{key}_limit']]
        whole = 'steady' in read and 'kurtosis' in read
        rows.append([
            names[channel],
            f'{" and ".join(over).capitalize()} over {"its limit" if len(over) == 1 else "their limits"}'
            if over else 'Within both limits' if whole else 'Within its limit',
            *('' if key not in read else sized(read[key], 'frames' if key == 'frames' else None)
              for key in ('kurtosis', 'kurtosis_median', 'kurtosis_limit', 'frames', 'steady',
                          'steady_limit'))])
    return [v.table(f'{_READ}{name}, as filled', (
        'Channel', 'Result', 'Kurtosis, highest frame', 'Kurtosis, median frame',
        'Kurtosis limit', 'Frames', 'Steady level [standard deviations]', 'Steady level limit'),
        rows)
        ] if rows else []


class _Before:
    """What a derivation already has of a record it is to screen again: the settings a person
    stated, what a person decided about the findings, and what a person's screen found."""

    def __init__(self, project: Any, derivation: str, name: str) -> None:
        self.stated: dict[str, tuple[Any, Any, int]] = {}
        #: the actions a person chose: the params of each, and the findings acted on
        #: and the step, from 0, each is
        self.decided: list[tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]], int]] = []
        self.found: list[dict[str, Any]] = []
        steps = project[derivation].steps if derivation else []
        at = next((k for k in range(len(steps) - 1, -1, -1) if steps[k]['operation'] == SCREEN
                   and not steps[k].get('by_hand')
                   and name in [each['name'] for each in steps[k]['reads']]), None)
        if at is None:
            return
        step = steps[at]
        self.stated = {key: (step['params'][key], who, at + 1)
                       for key, who in step['chosen'].items()
                       if key in STATED and who['by'] == 'person'}
        where = [each['name'] for each in step['reads']].index(name)
        copy = step['produced'][where]['name']
        carried = next((each['carried'] for each in step.get('quality', ())
                        if each['record'] == name and 'carried' in each), None)
        by_agent = step.get('recorded_by', {}).get('by') == 'agent'
        # a derivation brought up to date runs each of its steps again, whoever chose it
        whoever = asked_again() is not None
        acts = [(k, each) for k, each in enumerate(steps) if k > at and each['operation'] == APPLY
                and not each.get('by_hand')
                and each['reads'][0]['name'] == copy
                and (whoever or each['chosen']['action']['by'] == 'person')]
        left = [entry['sha256'] for each in steps[at:] if not each.get('by_hand')
                for entry in each['produced'] if entry['name'] == copy][-1]
        held = (kept.screen_of(project[copy])
                if copy in project and content_hash(project[copy]) == left else None)
        if held is None:
            if acting.agent() is not None and (carried or acts or not by_agent):
                raise refused(f'{copy}, which holds what a person found and decided, is not as '
                              f'{derivation} left it; a person screens it again. Tell the person: '
                              'that the copy changed, and that they screen it again with Screen '
                              'Data', 'person_only')
            return
        self.found = (carried or []) if by_agent else [
            each for _number, each in kept.in_force(held)]
        self.decided = [(each['params'], each['chosen'],
                         [held['findings'][number - 1] for number in
                          parse_id_runs(each['params']['findings'], 'a finding')], k)
                        for k, each in acts]


def _stated(before: Mapping[str, _Before], params: Resolved
            ) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    """The settings a person stated for these records that this run keeps, who chose each, and
    a note of each. A person changes one by sending it; an agent does not change one."""
    values, chosen, notes = {}, {}, []
    agent, sent = acting.agent(), params.given - acting.preselected()
    for key, words in STATED.items():
        held = {name: each.stated.get(key) for name, each in before.items()}
        if not any(held.values()) or (agent is None and key in sent):
            continue
        if len({None if each is None else str(each[0]) for each in held.values()}) > 1:
            raise refused(f'a person stated {words} for {", ".join(n for n in held if held[n])} '
                          'and not the same for the others; screen them apart')
        values[key], chosen[key], step = next(iter(held.values()))
        typed_units.kept({key: step})
        notes.append(f'Kept {words}, {values[key]}, as a person stated it in step {step}'
                     + (f'; agent {agent} asked for {params[key]}.'
                        if key in params.given and params[key] != values[key] else '.'))
    return values, chosen, notes


def _by_name(line: str, labels: Sequence[str]) -> tuple[int, int] | None:
    """The two channels a line names with a comma or a space between; None where it does not. A
    name may hold either itself."""
    line = line.strip()
    found = {(i, j) for i, one in enumerate(labels) for j, two in enumerate(labels)
             if line.startswith(one) and line.endswith(two) and len(line) > len(one) + len(two)
             and not line[len(one):len(line) - len(two)].strip(' ,;\t')}
    return next(iter(found)) if len(found) == 1 else None


def _pairs(text: str, name: str, labels: Sequence[str]) -> list[tuple[int, int]]:
    """The channels, from 0, that each line of `text` says share a signal, by their names or by
    their numbers."""
    out, count = [], len(labels)
    for line in filter(str.strip, text.split('\n')):
        named = _by_name(line, labels)
        if named is not None and named[0] != named[1]:
            out.append(named)
            continue
        wrong = refused(f'{line.strip()!r} is not two channels of {name}, which has {count}: '
                        f'{first_few(list(dict.fromkeys(labels)))}. Type two of the names with a '
                        'comma between', detail=of_param('shared'))

        def there(channel: int, wrong: Exception = wrong) -> None:
            if not 1 <= channel <= count:
                raise wrong

        if re.search(r'[^\d\s,-]', line):
            raise wrong
        ids = parse_id_runs(line, 'a channel', there)
        if len(ids) != 2:
            raise wrong
        out.append((ids[0] - 1, ids[1] - 1))
    return out


def _tested_together(project: Any, derivation: str, names: Sequence[str]) -> int:
    """How many channel records a derivation tests for spikes and a steady level, in this step or another:
    those of every time history of its event, and of the records named."""
    event = _event(project, derivation)
    listed = [] if event is None else [each['object'] for each in event['sources']]
    return sum(project[name].num_records for name in dict.fromkeys((*names, *listed))
               if name in project and _kind(project, name) == 'time_history')


def _under_nyquist(project: Any, params: Mapping[str, Any], names: Sequence[str]) -> None:
    """Refuse a frequency no record has data at."""
    if not (params['lowest_hz'] or params['highest_hz']):
        return
    for name in names:
        try:
            most = float(project[name].sample_rate) / 2.0
        except ValueError:                   # unevenly sampled, which Screen itself speaks of
            continue
        for key, called in (('lowest_hz', 'Lowest frequency of interest'),
                            ('highest_hz', 'Highest frequency of a shock')):
            if params[key] > most:
                raise refused(f'{called} is {hertz(params[key])}, and {name} holds nothing above '
                              f'{hertz(most)}, half the rate it was sampled at. Type one under '
                              'that, or 0 for none', detail=of_param(key))


def _label_of(project: Any, derivation: str, name: str) -> str | None:
    """Whether an object is measured or simulated: as it says, or as the event says of the source
    it was made from."""
    return (getattr(project.get(name), 'source', None)
            or listed_sources(project, derivation).get(name, {}).get('label'))


def _screened_with(project: Any, derivation: str, names: list[str]) -> tuple[list[str], list[str]]:
    """The records to screen, with those an earlier step screened together with one of them: that
    step is done again whole, for two that stand would each say something of one record. And a note
    of any it adds. A record that is gone leaves its step as it is, and one that was taken out of
    the event since is not screened again."""
    record, out = project[derivation], list(names)
    for step in record.steps:
        if step['operation'] != SCREEN or step.get('by_hand'):
            continue
        left = sources_left(project, record, step)
        read = [record.aliases.get(each['name'], each['name']) for each in step['reads']
                if each['name'] not in left]
        if set(read) & set(out) and all(each in project for each in read):
            out += [each for each in dict.fromkeys(read) if each not in out]
    more = out[len(names):]
    if not more:
        return out, []
    return out, [(f'{first_few(more, "records")} screened again too: an earlier step screened '
                  f'{"it" if len(more) == 1 else "them"} together with {names[0]}.')]


def _screens_before(project: Any, derivation: str, names: Sequence[str]
                    ) -> tuple[list[int], list[int]]:
    """The steps, from 0, that screened these records and no other the event still has, and those
    that acted on a finding of the copies they made."""
    record = project[derivation]
    steps, called = record.steps, record.aliases
    live = [k for k, step in enumerate(steps) if step['operation'] == SCREEN
            and not step.get('by_hand')
            and {called.get(each['name'], each['name']) for each in step['reads']}
            - {called.get(each, each) for each in sources_left(project, record, step)}
            <= set(names)]
    copies = {entry['name'] for k in live for entry in steps[k]['produced']}
    return live, [k for k, step in enumerate(steps) if step['operation'] == APPLY
                  and not step.get('by_hand') and step['reads'][0]['name'] in copies]


def _acts_on_others(record: DerivationRecord, k: int | None, names: Sequence[str]) -> list[int]:
    """The steps, from 0, that acted on a finding of a copy step `k` made of a record that is none
    of these: done again on these alone, it makes no such copy."""
    steps = record.steps
    if k is None or k >= len(steps):
        return []
    copies = {entry['name'] for at, entry in enumerate(steps[k]['produced'])
              if not {record.aliases.get(each, each) for each in made_from(steps[k], at)}
              & set(names)}
    return [j for j, step in enumerate(steps) if step['operation'] == APPLY
            and not step.get('by_hand') and step['reads'][0]['name'] in copies]


def screen_data(project: Any, params: Resolved) -> list[dict]:
    """`project.screen_data`: every check on each record named, or on each time history of the
    derivation's event, kept with a copy of the record on its true time. What it does again of a
    record screened before is one act, however many steps it is."""
    from .ops_specify_redo import one_act  # it reads this module

    with one_act(project, params['derivation']):
        return _screen_data(project, params)


def _screen_data(project: Any, params: Resolved) -> list[dict]:
    names, notes = _named(project, params, screened=False)
    derivation = params['derivation']
    names, copies = _sources_of(project, derivation, names)
    notes += copies
    earlier: tuple[list[int], list[int]] = [], []
    if derivation and being_replayed() is None and asked_again() is None:
        names, with_it = _screened_with(project, derivation, names)
        notes += with_it
        if with_it:
            params = params.with_values({**params, 'source': names[0],
                                         'more': '\n'.join(names[1:])})
        earlier = _screens_before(project, derivation, names)
    elif derivation and being_replayed() is None:
        earlier = [], _acts_on_others(project[derivation], asked_again(), names)
    if params['afresh'] and derivation and acting.agent() is not None:
        raise refused('screening afresh drops what a person stated and decided, and is a '
                      'person\'s alone; screen again without afresh, which keeps it. Tell the '
                      'person: what you would have dropped and why, and that they screen it afresh '
                      'with Screen Data', 'person_only')
    before = {} if params['afresh'] else {name: _Before(project, derivation, name)
                                          for name in names}
    stated, chosen, said_kept = _stated(before, params)
    params = params.with_values({**params, **stated})
    signal = _signal(project, params)
    params = _settled(params, names, signal=signal)
    replayed = being_replayed()
    in_order(params['lowest_hz'], params['highest_hz'], 'Lowest frequency of interest',
             'Highest frequency of a shock')
    quiet = _quiet_stretch(params, {name: project[name] for name in names})
    if params['highest_hz'] > 0.0 and signal not in ('shock', 'pyroshock') and replayed is None \
            and 'highest_hz' in getattr(params, 'given', ()):
        notes.append(f'Highest frequency of a shock of {hertz(params["highest_hz"])} was not used: '
                     f'the record was read as {SIGNAL_LABELS[signal].lower()} data.')
    if replayed is None:
        _under_nyquist(project, params, names)
    # a replay has no event to count them of, and an older step made each test at its own level
    tests = (_tested_together(project, derivation, names) if replayed is None else next(
        (each['steady_tests'] for each in replayed.record.steps[replayed.step].get('quality', ())
         if 'steady_tests' in each), None))
    views = []
    with step_of(project, SCREEN, params, 'screen',
                 {'source': names[:1], 'more': names[1:]}) as step:
        made, carried, shown = [], {}, []
        step.chosen = chosen
        # all of them before any goes in, so one refused leaves nothing behind
        bar = Passed(len(names))
        for name in names:
            history = project[name]
            count = len(_pairs(params['shared'], name, _labels(history)))
            with core_refusals():
                refuse_over(memory_to_screen(len(history.abscissa), history.num_records, count),
                            f'Screening {name}, {_extent(history)},', LESS)
            notes += _held_whole(history, name)
            if large := too_large(history):
                raise refused(f'In {name}, {large}. No sensor reads that: import the record again '
                              'with its scale put right, or without that sample')
        for number, name in enumerate(names):
            bar.at(number)
            history = project[name]
            with core_refusals():
                made.append(screen_record(
                    history, name, signal, highest=params['highest_hz'],
                    lowest=params['lowest_hz'], quiet=quiet,
                    full_scale=params['full_scale'], interval=params['interval_s'],
                    shared=_pairs(params['shared'], name, _labels(history)),
                    tests=tests, progress=bar.within))
            # what a person's screen found, an agent's does not lose
            if acting.agent() is not None and derivation:
                carried[name] = [{**each, 'action': '', 'done': False}
                                 for each in before[name].found]
            elif replayed is not None:
                carried[name] = next((each['carried'] for each in replayed.record.steps[
                    replayed.step].get('quality', ())
                    if each['record'] == name and 'carried' in each), [])
            if carried.get(name):
                screened, held = made.pop()
                lost = kept.carrying(held, carried[name], history.num_records)
                made.append((kept.with_screen(screened, held), held))
                said_kept += [f'Kept, though not found again: {title} of {name}, which a '
                              'person\'s screen found.' for title in lost]
        with project.journal_as(f'# Screen Data on {names!r} is not replayable'):
            for name, (history, held) in zip(names, made, strict=True):
                with core_refusals():
                    added = _put(project, name, history, params['derivation'])
                step.produced.append(added)
                step.quality.append({**_judged(name, held, history.source, _labels(history)),
                                     'made': [len(step.produced) - 1],
                                     **({} if tests is None else {'steady_tests': tests}),
                                     **({'carried': carried[name]} if carried.get(name)
                                        else {})})
                shown.append((added, held, _label_of(project, derivation, name)))
        step.note = joined([*notes, *said_kept])
    left_out: list[int] = []
    again: list[int] = []
    for name, added in zip(names, step.produced, strict=True):
        for given, who, findings, at in before[name].decided if name in before else ():
            # brought up to date, what was decided takes the place of the step it was
            instead = None if step.again is None else at
            done, said = _decided_again(project, params, added, given, who, findings, instead)
            # what was read of it once more stands for what was read before
            again_of = {view['title'] for view in done}
            views = [view for view in views if view['title'] not in again_of
                     or not view['title'].startswith(_READ)]
            # the record is shown once, as the last of what was decided left it
            views += [view for view in done if view['title'] not in (added, f'Found in {added}')]
            said_kept += said
            if instead is not None:
                (left_out if not done else again).append(at)
    shown = [(added, _screen(added, project[added]), label) for added, _held, label in shown]
    views = [*(_said_of_several(shown) if len(shown) > 1 else _said_of_screen(*shown[0])), *views]
    if step.again is not None:
        # what else was made of the records before, which this one replaces
        left_out += [k for each in earlier for k in each if k not in (step.again, *again)]
    if left_out := sorted(set(left_out)):
        _edited(project, derivation, 'take_out', left_out, chosen_by(['it'], ['it'])['it'])
    notes += said_kept
    if notes:
        views.append(v.reading('Notes', v.notes(notes, 'warn')))
    return views


def _of_any(project: Any, name: str) -> str | None:
    """The same of an object no derivation is named with: what the one that made it says."""
    return next(filter(None, (_label_of(project, held, name) for held, obj in project.items()
                              if isinstance(obj, DerivationRecord))),
                getattr(project[name], 'source', None))


def show_findings(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.screen_findings`: what a screened record holds. Nothing is changed."""
    history = project[params['data']]
    return _said_of_screen(params['data'], _screen(params['data'], history),
                           _of_any(project, params['data']))


def _screen(name: str, history: TimeHistory) -> dict[str, Any]:
    held = kept.screen_of(history)
    if held is None:
        raise refused(f'{name} was not screened, or its samples were changed since; screen it '
                      'first', detail=of_param('data'))
    return held


# ---- one action on one finding --------------------------------------------------------------


def suggested_corner(samples: int, rate: float, signal: str, highest: float) -> tuple[float, str]:
    """A high-pass corner in Hz, and why: ten over the record's length, and for a shock no
    higher than its ceiling (`highest_high_pass`)."""
    corner = 10.0 * rate / samples
    why = f'ten over the record\'s length of {lasting(samples / rate)}'
    if signal in ('shock', 'pyroshock'):
        most = highest_high_pass(highest)
        if corner > most:
            return most, (f'the highest a shock read to {hertz(highest)} takes: {why} would be '
                          f'{hertz(corner)}, which can hide a zero shift')
    return corner, why


def _decider(chosen: Mapping[str, Any]) -> str:
    who = chosen.get('action', {})
    return f'agent {who.get("name", "")}'.strip() if who.get('by') == 'agent' else 'a person'


def _decided_again(project: Any, params: Resolved, name: str, given: Mapping[str, Any],
                   who: Mapping[str, Any], findings: Sequence[Mapping[str, Any]],
                   instead: int | None = None) -> tuple[list[dict], list[str]]:
    """What a person decided about the findings of a record, done again on the new copy of it as
    a step of its own, which says it is the person's; and a note of any that is not there. The
    step takes the place of step `instead`, from 0, where one is given."""
    now = {kept.named(kept.finding_of(each), ''): number for number, each in
           enumerate(_screen(name, project[name])['findings'], 1)}
    wanted = [now.get(kept.named(kept.finding_of(each), '')) for each in findings]
    notes = [f'Not found again, so {_action(given["action"])} was not done about it: '
             f'{kept.finding_of(each).title} of {name}.'
             for number, each in zip(wanted, findings, strict=True) if number is None]
    numbers = [str(number) for number in wanted if number is not None]
    if not numbers:
        return [], notes
    again = params.with_values({**given, 'data': name, 'findings': ' '.join(numbers),
                                'derivation': params['derivation']})
    as_screened = project[name]
    try:
        # a step of its own: what is said of the screening it follows is not said of it
        with by_rules('', {}), doing_again(instead):
            return apply_action(project, again, dict(who)), [*notes, (
                f'Done again on {name}, as {_decider(who)} decided: {_action(given["action"])}.')]
    except ProtocolError as error:
        if project[name] is not as_screened:
            with in_place_of(project, [name]):
                project[name] = as_screened
        return [], [*notes, f'{_action(given["action"])} was not done again on {name}: {error}']


def _numbered(name: str, held: Mapping[str, Any], number: int) -> dict[str, Any]:
    """The finding of a screened record that its table numbers so."""
    if not 1 <= number <= len(held['findings']):
        raise refused(f'{name} has findings 1 to {len(held["findings"])}, not {number}')
    return held['findings'][number - 1]


class _Work:
    """A screened record while actions are applied to it: its samples, its mask and its screen,
    copies until the operation puts them back."""

    def __init__(self, name: str, history: TimeHistory, params: Mapping[str, Any],
                 decided: bool = False) -> None:
        self.name, self.params = name, params
        #: whether a person decided it, whoever asks for it to be done again
        self.decided: bool = decided
        self.held: dict[str, Any] = _screen(name, history)
        self.history: TimeHistory = history
        self.mask: TimeMask | None = kept.mask_of(self.held)
        self.signal: str = self.held['signal']
        self.notes: list[str] = []
        self.made: list[Repair] = []
        #: what the actions themselves left to look at, for the step
        self.found: list[SpecifyFinding] = []
        #: what the checks made again read of each channel (`Screening.readings`)
        self.read: tuple[dict[str, Any], ...] = ()

    def finding(self, number: int) -> dict[str, Any]:
        return _numbered(self.name, self.held, number)

    def apply(self, number: int, action: str) -> None:
        """Do `action` about one finding, or refuse it."""
        held = self.finding(number)
        finding = kept.finding_of(held)
        if held.get('cleared'):
            raise refused(f'finding {number}, {finding.title.lower()}, no longer holds: the checks '
                          'made again once the gaps were filled did not find it')
        allowed = [a for a in (finding.default_action, *finding.actions) if a != 'review']
        # leaving a whole record out is open to any finding of it
        if action not in (*allowed, 'reject_record'):
            if action == 'interpolate' and finding.kind in ('gap', 'missing') \
                    and self.signal != 'pyroshock':
                raise refused(f'no run of missing samples here is of {FILL_SAMPLES} samples or '
                              'shorter with data on both sides; they stay masked')
            if (finding.kind, action) == ('skew_not_determined', 'align'):
                raise refused(f'{finding.channel_name} was not moved: the skew was not determined, '
                              f'since {SKEW_UNKNOWN[finding.details["facts"]["why"]]}')
            raise refused(f'finding {number}, {finding.title.lower()}, takes '
                          f'{", ".join(map(_action, dict.fromkeys((*allowed, "reject_record"))))}'
                          f', not {_action(action)}')
        if finding.person_only and acting.agent() is not None and not self.decided:
            raise refused(f'finding {number}, {finding.title.lower()}, is a person\'s to settle: '
                          'no default does. Tell the person: the finding word for word and the '
                          'action you recommend, and that they settle it with Apply Action',
                          'person_only')
        if held.get('done'):
            raise refused(f'finding {number} was settled by {_action(held["action"])}, which '
                          'changed the record; screen the record again, afresh, to undo it')
        if action in ELSEWHERE:
            raise refused(f'{_action(action)} is not done here: {ELSEWHERE[action]}')
        if self.mask is None and action not in ('reject_record', 'keep'):
            raise refused(f'{self.name} could not be read, so there is nothing to work on')
        if action == 'keep' and self.mask is None:
            raise refused(f'{self.name} could not be read, so it cannot be used as it is')
        done = getattr(self, f'_{action}', None)
        held['done'] = bool(done(finding, held)) if done is not None else False
        held['action'] = action
        if action == 'drop_cross_terms':
            # the cross terms of a pair are dropped once, whichever finding of the pair asked
            for _number, other in kept.in_force(self.held):
                if not other['action'] and action in (other['default_action'], *other['actions']) \
                        and other['channel'] == held['channel'] and (
                            other['details'].get('against_name') ==
                            held['details'].get('against_name')):
                    other.update(action=action, done=False)
        held.pop('settled', None)
        held.pop('still', None)
        if (finding.kind, action) == ('spike', 'mask'):
            self._read_kurtosis_again(finding.channel)

    # ---- what each action does; True where it changed the samples, the mask or the averaging

    def _channels(self, finding: SpecifyFinding) -> list[int]:
        of = finding.channels
        return list(range(self.history.num_records)) if of is None else list(of)

    def _put(self, channel: int, repaired: Repaired) -> bool:
        held = self.history.stored
        if isinstance(held, StoredRows):
            # a channel repaired is kept in memory beside the file's others
            refuse_over(2.0 ** 30 + held.in_memory + 32.0 * held.shape[1],
                        f'Repairing {self.history.record_label(channel)} of {self.name}, '
                        f'{_extent(self.history)},',
                        f'{LESS}, or leave some of its channels out')
        self.history, self.mask, repair = with_repair(self.history, self.mask, channel, repaired)
        self.made.append(repair)
        return True

    def _values(self, channel: int) -> tuple[np.ndarray, np.ndarray]:
        return samples(self.history, channel), self.mask.valid_of(channel)

    def _unmoved(self, channel: int) -> None:
        """Spikes and frames were found by sample, and aligning moves the samples."""
        name = self.history.record_label(channel)
        if any(r.kind == 'align' and r.key == self.history.channel_key(channel)
               for r in (*kept.repairs_of(self.held), *self.made)):
            raise refused(f'{name} was aligned since it was screened, so the samples found are '
                          'not where they were; screen the record again and align it last')

    def _mask(self, finding: SpecifyFinding, held: Mapping[str, Any]) -> bool:
        if finding.kind not in ('spike', 'kurtosis'):
            return False                                        # masked by the screen itself
        self._unmoved(finding.channel)
        if finding.kind == 'spike':
            self.mask = self.mask.mark_runs(held['runs'], 'spike', finding.channel)
            return True
        if finding.details.get('frames_over', len(finding.times)) > len(finding.times):
            raise refused(f'{finding.details["frames_over"]} frames have a high kurtosis, more '
                          'than a finding lists: leave the channel out, or leave it as it is '
                          'and derive the test by a method that keeps the peaks')
        start, rate = self.mask.start, self.mask.sample_rate
        self.mask = self.mask.mark_runs(
            [(round((a - start) * rate), min(round((b - start) * rate), self.mask.samples))
             for a, b in finding.times], 'user', finding.channel)
        return True

    def _read_kurtosis_again(self, channel: int) -> None:
        """A high kurtosis of frames whose spikes are now masked: settled where the samples left
        in every one of them are under the threshold, and otherwise open, saying why."""
        x, ok = self._values(channel)
        for number, held in kept.in_force(self.held):
            if held['kind'] != 'kurtosis' or held['channel'] != channel or held['action']:
                continue
            finding = kept.finding_of(held)
            listed, over = len(finding.times), finding.details.get('frames_over', 0)
            start, rate = self.mask.start, self.mask.sample_rate
            read, short = [], 0
            for a, b in finding.times:
                frame = slice(round((a - start) * rate), round((b - start) * rate))
                left = x[frame][ok[frame]]
                if left.size >= KURTOSIS_SAMPLES:
                    read.append(float(frame_kurtosis(left[None])[0]))
                else:
                    short += 1
            high = sum(not value <= finding.limit for value in read)
            said = f'finding {number}, high kurtosis of {self.history.record_label(channel)}'
            if over > listed:
                why = f'it is of {over} frames and lists {listed}, so not every one can be read again'
            elif high:
                why = (f'{high} of its {count_of(listed, "frame")} {"are" if high > 1 else "is"} '
                       f'still over '
                       f'{finding.limit:g} without the masked samples, {max(read):.4g} at most')
            elif short:
                why = f'too few samples are left in {short} of its {count_of(listed, "frame")} to read one'
            else:
                held['action'] = 'mask'
                held['settled'] = {'kurtosis': kept.rounded(max(read)),
                                   'limit': kept.rounded(finding.limit)}
                self.notes.append(f'Settled {said}: without the masked samples it is '
                                  f'{max(read):.4g} at most, under '
                                  f'{finding.limit:g}.')
                continue
            held['still'] = f'Masking the spikes did not settle it: {why}.'
            self.notes.append(f'Still open, {said}: {why}.')

    def _keep(self, finding: SpecifyFinding, held: Mapping[str, Any]) -> bool:
        if finding.kind in ('flat', 'dead'):
            self.mask = self.mask.clear(np.ones(self.mask.samples, bool), finding.channel,
                                        ('flat',))
            return True
        if finding.kind == 'noise_floor':
            self.held['bands'].pop(str(finding.channel), None)
            return True
        return False

    def _interpolate(self, finding: SpecifyFinding, held: Mapping[str, Any]) -> bool:
        pyro = self.signal == 'pyroshock'
        if finding.kind == 'spike':
            self._unmoved(finding.channel)
            x, ok = self._values(finding.channel)
            return self._put(finding.channel, replace_spikes(
                x, held['runs'], ok, widen=self.params['widen'], pyroshock=pyro))
        if pyro:
            raise refused('no gap in a pyroshock is filled')
        filled = left = 0
        for channel in self._channels(finding):
            done = (self._salvaged(channel) if self.signal == 'shock'
                    else self._bridged(channel, finding.kind))
            if done is not None:
                self._put(channel, done)
                filled += len(done.repair.runs)
            left += sum(r.reason in ('gap', 'missing') for r in self.mask.runs(channel))
        if not filled:
            raise refused(f'no run of missing samples here is of '
                          f'{count_of(self.params["longest"], "sample")} '
                          'or shorter with data on both sides; they stay masked')
        if left:
            self.notes.append(f'Still masked: {count_of(left, "run")} of missing samples, '
                              f'longer than {count_of(self.params["longest"], "sample")} or '
                              f'beside other '
                              'masked ones.')
        return True

    def _bridged(self, channel: int, kind: str) -> Repaired | None:
        """The short runs of a channel that are missing and nothing else. One that touches a
        clipped or a held sample is not bridged: the line would start from it."""
        x, ok = self._values(channel)
        done = fill_gap(x, ok, method='linear', longest=self.params['longest'])
        codes = self.mask.codes_of(channel)
        missing = TimeMask.empty(self.mask.samples, self.mask.sample_rate, 1)
        flags = np.ones(self.mask.samples, bool)
        only = missing.mark(flags, 'gap').mark(flags, 'missing').codes[0, 0]
        runs = [run for run in done.repair.runs if not np.any(codes[run[0]:run[1]] & ~only)]
        if not runs:
            return None
        values, valid = np.array(x, dtype=float), ok.copy()
        for a, b in runs:
            values[a:b], valid[a:b] = done.values[a:b], True
        return Repaired(values, valid, replace(
            done.repair, runs=tuple(runs), samples=sum(b - a for a, b in runs)))

    def _salvaged(self, channel: int) -> Repaired | None:
        """A shock's gaps by the rule of its events (`shock_environment.salvage`)."""
        _x, ok = self._values(channel)
        shocks = self.history.shocks or ()
        if not shocks:
            raise refused('a gap in a shock is filled inside a marked event alone; mark the '
                          'shocks of the record and screen it again')
        rate, history, held = self.mask.sample_rate, self.history, self.mask.valid
        runs = []
        for shock in shocks:
            a, b = shock.bounds(rate)
            here = [(a + r.first, a + r.stop) for r in runs_of(~ok[a:b])]
            if here:
                history, held = salvage(history, shock, str(history.response_dof[channel]), held)
                runs += here
        if not runs:
            return None
        return Repaired(samples(history, channel), held[channel], Repair(
            'interpolate', sum(b - a for a, b in runs), runs=tuple(runs),
            settings={'method': 'linear', 'of': 'the events of a shock'}))

    def _remove_mean(self, finding: SpecifyFinding, held: Mapping[str, Any]) -> bool:
        return self._trend(finding, 0)

    def _detrend(self, finding: SpecifyFinding, held: Mapping[str, Any]) -> bool:
        return self._trend(finding, self.params['order'])

    def _trend(self, finding: SpecifyFinding, order: int) -> bool:
        if self.signal == 'pyroshock':
            raise refused('a pyroshock takes a high-pass alone: taking a trend out can hide a '
                          'zero shift')
        return self._put(finding.channel, remove_trend(*self._values(finding.channel),
                                                       order=order))

    def _high_pass(self, finding: SpecifyFinding, held: Mapping[str, Any]) -> bool:
        rate, highest = self.mask.sample_rate, self.held['highest']
        shock = self.signal in ('shock', 'pyroshock')
        corner = self.params['corner_hz']
        if not corner:
            corner, why = suggested_corner(self.mask.samples, rate, self.signal, highest)
            self.notes.append(f'High-passed at {hertz(corner)}, {why}.')
        x, ok = self._values(finding.channel)
        # a shock and a pyroshock are held to one ceiling
        return self._put(finding.channel, high_pass(
            x, rate, ok, corner=corner, pyroshock=shock, highest=highest if shock else None))

    def look_at_fills(self) -> None:
        """What the straight lines now in each channel an action drew one in did to it
        (`core.screening.check_fill`), those of the actions before among them."""
        lined = {r.key for r in self.made if r.kind == 'interpolate'}
        steady = SIGNALS[self.signal] in LEVEL_HOLDS
        for channel in range(self.history.num_records) if lined else ():
            key = self.history.channel_key(channel)
            if key not in lined:
                continue
            found = check_fill(
                self.history, self.mask, channel, lines_drawn(
                    (*kept.repairs_of(self.held), *self.made), key, self.mask.samples),
                kept.averaging_of(self.held), high=self.held['highest'], name=self.name,
                frames=steady)
            if found is not None:
                self.found.append(found)

    def check_again(self) -> None:
        """Every check made again on the record as filled, once an action drew lines in it. What
        rested on the samples that were missing and is not found now no longer holds, and what
        is found only now is added. What the mask itself rests on stays, and so does whatever
        was decided."""
        if not any(each.kind == 'interpolate' for each in self.made):
            return
        asked = self.held.get('asked') or {}
        quiet, mask = asked.get('quiet'), self.mask
        if quiet:
            # the screen masks the stretch itself, and reads the noise from it
            there = mask.clear(np.ones(mask.samples, bool)).mark_times([quiet])
            for channel in range(self.history.num_records):
                mask = mask.clear(~there.valid_of(channel), channel, ('user',))
        moved = any(each.kind == 'align' for each in (*kept.repairs_of(self.held), *self.made))
        shared = [] if moved else asked.get('shared') or []
        ranges = asked.get('full_scale') or 0.0
        said = screen(
            self.history, signal=SIGNALS[self.signal], names=[self.name],
            averaging=kept.averaging_of(self.held), masks=[mask],
            full_scales=[ranges] if ranges > 0.0 else None, quiet=[quiet] if quiet else None,
            shared=[SharedSignal((0, a), (0, b)) for a, b in shared],
            lowest_frequency=asked.get('lowest') or None, tests=asked.get('tests'))
        self.read = said.readings[0]
        if said.masks[0] is None:
            self.notes.append('The checks could not be made again on the record as filled: '
                              f'{said.findings[0].effect}')
            return
        again = {*OF_WHAT_IS_LEFT, *(TIMING if shared else ()), *(('noise_floor',) if quiet else ())}

        def reread(kind: str, details: Mapping[str, Any]) -> bool:
            unmade = details.get('check')
            return (bool(shared) if unmade == 'timing' else bool(quiet) if unmade == 'noise floor'
                    else kind in again)

        now = [each for each in said.findings if reread(each.kind, each.details)]
        if self.held['dropped'] or any(each['action'] == 'reject_channel'
                                       for each in self.held['findings']):
            # frames are counted over the channels still used
            used = [k for k in range(self.history.num_records)
                    if k not in kept.channels_out(self.held)]
            now = [each for each in now if each.kind != 'few_averages'] + (
                check_averages(self.history, self.mask, kept.averaging_of(self.held),
                               channels=used, name=self.name).findings
                if used and SIGNALS[self.signal] in LEVEL_HOLDS else [])
        found = {kept.named(each, ''): each for each in now}
        gone = []
        for _number, held in kept.in_force(self.held):
            finding = kept.finding_of(held)
            if found.pop(kept.named(finding, ''), None) is None \
                    and reread(finding.kind, finding.details) \
                    and not (held['action'] or held.get('still') or held.get('carried')):
                held['cleared'] = True
                gone.append(finding.title)
        reframed = any(each['kind'] == 'few_averages' and each.get('done')
                       for each in self.held['findings'])
        new = [each for each in found.values()
               if not (each.kind == 'few_averages' and reframed)]
        called = next((each['record_name'] for each in self.held['findings']), self.name)
        self.held['findings'] += _as_held([replace(each, record_name=called) for each in new],
                                          self.history, self.mask, self.signal, asked.get('tests'))
        if quiet:
            left = {each['channel'] for each in self.held['findings']
                    if each['kind'] == 'noise_floor' and each['action']}
            self.held['bands'] = {
                **{k: spans for k, spans in self.held['bands'].items() if int(k) in left},
                **{str(k): plain(spans) for k, spans in said.bands[0].items() if k not in left}}
        self.notes.append('Every check was made again on the record as filled.' + (
            f' No longer so: {first_few(list(dict.fromkeys(gone)), "findings")}.' if gone else '')
            + (f' Found now: {first_few(list(dict.fromkeys(each.title for each in new)), "findings")}.'
               if new else ''))

    def _align(self, finding: SpecifyFinding, held: Mapping[str, Any]) -> bool:
        x, ok = self._values(finding.channel)
        unknown = finding.details.get('drift_unknown')
        self.notes.append(
            f'{finding.channel_name} was moved by the skew alone.' + (
                ' Whether the skew changes along the record was not determined: '
                f'{DRIFT_UNKNOWN[unknown]}.' if unknown else ''))
        self.found += [each for each in map(kept.finding_of, self.held['findings'])
                       if (each.kind, each.channel) == ('drift_not_determined', finding.channel)
                       and each not in self.found]
        if any((each['kind'], each['channel']) == ('drift', finding.channel)
               for each in self.held['findings']):
            self.notes.append('It was moved by the mean skew. The skew changes along the record, '
                              'which no shift puts right, and the finding of that stands.')
        self.notes.append(f'Only {finding.channel_name} was moved. Every channel its recorder '
                          'took is late by as much: name each with the reference to move it.')
        return self._put(finding.channel, align(x, finding.details['skew_seconds'],
                                                self.mask.sample_rate, ok))

    def _drop_channel(self, finding: SpecifyFinding, held: Mapping[str, Any]) -> bool:
        worst = finding.details.get('costliest_channel')
        if worst is None:
            raise refused('no one channel costs the frames, so leaving one out gains none')
        self.held['dropped'] = sorted({*self.held['dropped'], int(worst)})
        return True

    def _overlap(self, finding: SpecifyFinding, held: Mapping[str, Any]) -> bool:
        return self._average(overlap=0.5)

    def _shorten_frames(self, finding: SpecifyFinding, held: Mapping[str, Any]) -> bool:
        used = replace(kept.averaging_of(self.held), overlap=0.5)
        channels = [k for k in range(self.history.num_records)
                    if k not in kept.channels_out(self.held)]
        length, frames = _frames_for(self.mask, channels, used.frame_length)
        if frames < LEAST_FRAMES:
            self.notes.append(f'Even at {count_of(length, "sample")} to a frame there '
                              f'{agreeing(frames, "are")} '
                              f'{count_of(frames, "frame")}.')
        return self._average(frame_length=length, overlap=0.5)

    def _average(self, **changed: Any) -> bool:
        used = replace(kept.averaging_of(self.held), **changed)
        used = used.filled(self.mask.samples, self.mask.sample_rate)
        self.held['averaging'] = plain({f: getattr(used, f) for f in used.__dataclass_fields__})
        self.notes.append(f'Frames of {count_of(used.frame_length, "sample")}, '
                          f'{100.0 * used.overlap:.3g} % overlapped.')
        return True

    def finished(self) -> TimeHistory:
        """The record with what was done in it."""
        if self.mask is not None:
            self.held['mask'] = self.mask.as_dict()
        self.held['repairs'] += [kept.rounded(each.as_dict()) for each in self.made]
        return kept.with_screen(self.history, self.held)


def _frames_for(mask: TimeMask, channels: Sequence[int], longest: int) -> tuple[int, int]:
    """The longest frame of `longest` samples, or that halved, with `LEAST_FRAMES` whole ones
    half overlapped, and how many there are; the shortest where none has as many."""
    common, length = mask.take(channels).common(), int(longest)
    while True:
        frames = int(common.frame_starts(length, max(length // 2, 1)).size)
        if frames >= LEAST_FRAMES or length // 2 < SHORTEST_FRAME:
            return length, frames
        length //= 2


def _as_read(history: TimeHistory) -> tuple[Any, ...]:
    """All that a reduction reads of a screened record: its samples, its mask, the channels left
    out and the averaging. What was decided about a finding beside these changes no result."""
    screen = _screen('', history)
    mask, averaging = kept.mask_of(screen), kept.averaging_of(screen)
    held = hashlib.sha256()
    for _channel, _first, values in rows_of(history).blocks():
        held.update(np.ascontiguousarray(values))
    held.update(np.ascontiguousarray(history.abscissa))
    for channel in range(0 if mask is None else mask.channels):
        held.update(mask.valid_of(channel))
    return (held.digest(), history.num_records, mask is None,
            kept.left_out(screen), tuple(sorted(kept.channels_out(screen))), repr(averaging),
            repr(kept.bands_of(screen)))


def _said_why(params: Mapping[str, Any], chosen: Mapping[str, Mapping[str, Any]] | None = None
              ) -> list[str]:
    """Who decided it and why, as they typed it. `chosen` is who chose each value of an action
    decided before, which a new screen does again: whoever runs that screen decided nothing."""
    agent, why = acting.agent(), params['why'].strip()
    before = None if chosen is None else chosen.get('action', {})
    # an agent is named as itself, whatever it sends
    theirs = agent if before is None else before.get('name') if before.get('by') == 'agent' else None
    by = theirs or params['by'].strip() or (before or {}).get('name', '')
    said = [f'{"Decided by " + by if by else "Decided"}{": " + why if why else ""}.'] \
        if why or by and not theirs else []
    if before is not None and agent is not None:
        said.append(f'Done again by agent {agent}, which screened the record again.')
    return said


def apply_action(project: Any, params: Resolved, chosen: dict[str, Any] | None = None
                 ) -> list[dict]:
    """`project.apply_finding_action`: one action on the findings numbered, all of them or
    none. `chosen` says who chose each value of one a person decided before, which a new screen
    does again."""
    from .ops_specify_redo import one_act  # it reads this module

    with one_act(project, params['derivation']):
        return _apply_action(project, params, chosen)


def _apply_action(project: Any, params: Resolved, chosen: dict[str, Any] | None) -> list[dict]:
    name = params['data']
    screen = kept.screen_of(project[name])
    numbers = list(dict.fromkeys(parse_id_runs(
        params['findings'], 'a finding',
        None if screen is None else lambda number: _numbered(name, screen, number))))
    if not numbers:
        raise bad_request('number the findings to act on', of_param('findings'))
    issued = _held_elsewhere(project, name, params['derivation'])
    if issued and project[issued].frozen:
        raise refused(f'{name} was read by {issued}, which is issued, and does not change; '
                      'screen its record again, which makes a new copy')
    with core_refusals():
        project.check_not_issued(name)
    with step_of(project, APPLY, params, 'screen', {'data': [name]}) as step:
        was, was_hash = _as_read(project[name]), content_hash(project[name])
        work = _Work(name, project[name], params, chosen is not None)
        step.chosen = chosen or {}
        with core_refusals():
            for number in numbers:
                work.apply(number, params['action'])
            work.look_at_fills()
            work.check_again()
            made = work.finished()
        with project.journal_as(f'# {_action(params["action"])} on findings {numbers} of '
                                f'{name!r} is not replayable'):
            project[name] = made
        step.produced.append(name)
        step.note = joined([*work.notes, *_said_why(params, chosen)])
        step.quality.append({**_judged(name, work.held, made.source, _labels(made)),
                             'repairs': [each.as_dict() for each in work.made],
                             **({'findings': [cautioned(replace(each, record_name=name)).as_dict()
                                              for each in work.found]} if work.found else {}),
                             # what was read of it before is what is read of it now
                             **({'reads_as': was_hash} if _as_read(made) == was else {})})
    rows = [_fact(f'{_action(each.kind)}, {each.channel}',
                  each.said)
            for each in work.made]
    done = [v.reading('Repairs', rows)] if rows else []
    if work.found:
        done.append(v.table('Found while repairing', ('Finding', 'What can be done'), [
            (each.describe(), as_one(ways_out(each))) for each in work.found]))
    if work.notes:
        done.append(v.reading('Notes', [
            row for note in work.notes
            for row in v.notes([note], 'info' if note.startswith('Settled ') else 'warn')]))
    return [*done, *_said_of_screen(
        name, work.held, _label_of(project, params['derivation'], name)),
        *_read_filled(name, made, work.read)]


def effects_open(project: Any, record: DerivationRecord) -> dict[str, str]:
    """What each finding still open in the screened records a derivation made would do to the
    result, by the finding's words."""
    return {kept.named(finding, name): joined((
                finding.effect, kept.screen_of(project[name])['findings'][number - 1].get('still') or ''))
            for name in {entry['name'] for step in record.steps if step['stage'] == 'screen'
                         for entry in step['produced']} if name in project
            for number, finding, _said in _waiting(project[name])}


def _waiting(held: Any) -> list[Any]:
    screen = kept.screen_of(held)
    return [] if screen is None else list(kept.waiting(screen))


def actions_open(project: Any, record: DerivationRecord) -> dict[str, tuple[str, str, str]]:
    """What Apply Action takes for each finding still open in the screened records a derivation
    made, by the finding's words: the record, the finding's number there, and the actions. For a
    person `keep` is not among them: accepting the finding by name does the same, and says who."""
    out = {}
    not_here = {'review', *ELSEWHERE, *(('keep',) if acting.agent() is None else ())}
    for name in dict.fromkeys(entry['name'] for step in record.steps if step['stage'] == 'screen'
                              for entry in step['produced']):
        screen = kept.screen_of(project[name]) if name in project else None
        for number, finding, _said in [] if screen is None else kept.waiting(screen):
            actions = dict.fromkeys((finding.default_action, *finding.actions, 'reject_record'))
            out[kept.named(finding, name)] = (name, str(number), ', '.join(
                _action(each) for each in actions if each not in not_here))
    return out


# ---- reducing -------------------------------------------------------------------------------


class _Read:
    """A record to reduce: its samples without its screen, its mask, and what is left out."""

    def __init__(self, name: str, history: TimeHistory) -> None:
        self.name, self.screen = name, kept.screen_of(history)
        bare = kept.without_screen(history)
        self.why: str = '' if self.screen is None else kept.left_out(self.screen)
        #: what is not settled, as the step's quality holds it, and how many entries have it
        self.findings: list[dict[str, Any]] = []
        self.told: int = 0
        self.notes: list[str] = []
        self.mask: TimeMask | None
        if self.screen is None:
            self.history, self.mask = on_time_grid(bare)
            self.mask = finite_mask(self.history, self.mask)
            self.out: dict[int, str] = {}
            finding = SpecifyFinding.of(
                'not_screened', record_name=name,
                effect='No check was made on it: only the samples its times or its values show '
                       'to be missing were left out.', details={'samples': self.mask.samples},
                facts={'samples': self.mask.samples})
            self.holds(finding)
        else:
            self.history, self.mask = bare, kept.mask_of(self.screen)
            self.out = kept.channels_out(self.screen)
            open_ = kept.waiting(self.screen)
            for _number, finding, _said in open_:
                self.holds(finding)
            if open_:
                numbers = ', '.join(str(number) for number, *_rest in open_)
                self.notes.append(f'Reduced with {count_of(len(open_), "finding")} not settled: '
                                  f'number{"s" * (len(open_) != 1)} {numbers} at Screen')
        self.channels: list[int] = [k for k in range(self.history.num_records) if k not in self.out]
        with core_refusals():
            told_apart(self.history, self.channels, name)
        labels = _labels(self.history)
        self.notes += [f'{labels[k]} left out: {why}' for k, why in self.out.items()]
        self.repairs: tuple[Repair, ...] = () if self.screen is None else kept.repairs_of(self.screen)
        self.bands: dict[int, list[Any]] = {} if self.screen is None else kept.bands_of(self.screen)

    def holds(self, finding: SpecifyFinding, severity: str = '') -> None:
        """Record a finding as open. One of a screen matters as its kind does (`severity_of`): what
        it says of the quality of the data is a caution, with its sentence for the sheet
        (`core.screen_cautions`). One that is not a screen's is given its `severity`."""
        found = replace(finding, record_name=self.name)
        self.findings.append(
            {**found.as_dict(), 'severity': severity} if severity else
            {**cautioned(found).as_dict(),
             'severity': severity_of(finding.kind, finding.person_only)})

    def chosen(self, action: str) -> bool:
        return self.screen is not None and any(
            each['action'] == action for each in self.screen['findings'])

    @property
    def shock(self) -> bool:
        return self.screen is not None and SIGNALS[self.screen['signal']] == 'transient'

    def averaging(self, frame_s: float, overlap: float) -> tuple[Averaging, str]:
        """The averaging to use, over the whole record, and where it came from."""
        rate, samples = self.mask.sample_rate, self.mask.samples
        own = (self.history.averaging if self.screen is None
               else kept.averaging_of(self.screen))
        if frame_s > 0.0:
            window = {} if own is None else {'window': own.window, 'detrend': own.detrend,
                                             'window_parameter': own.window_parameter}
            used, said = Averaging(round(frame_s * rate), overlap=overlap / 100.0,
                                   **window), 'given'
        elif own is not None:
            used, said = own, 'the record\'s own'
            if self.screen is not None:
                said = {'default': 'the default'}.get(self.screen['averaging_from'], said)
        else:
            used, said = Averaging(max(min(round(FRAME_S * rate), samples), 2),
                                   overlap=0.5), 'the default'
        if used.frame_length > samples:
            raise refused(f'{self.name} holds {count_of(samples, "sample")}, and a frame is '
                          f'{used.frame_length}')
        return replace(used, start=0.0, frames=1).filled(samples, rate), said

    def judged(self, quality: Mapping[str, Any], of: str) -> dict[str, Any]:
        """A quality entry of a step, naming the record it was read from."""
        said = {**quality, 'record': self.name, 'spectrum': of,
                'notes': [*quality.get('notes', ()), *self.notes]}
        # each once, in the first entry after it was found
        new, self.told = self.findings[self.told:], len(self.findings)
        return {**said, 'findings': new} if new else said


def _maximax(read: _Read, averaging: Averaging, stretch_s: float, given: bool,
             progress: Callable[[int, int], None]
             ) -> tuple[Any, list[dict[str, Any]], Averaging, str]:
    """The highest, at each line, of the spectra of short stretches half overlapped, each one
    an average over frames the mask leaves whole. Unless a frame length was `given`, there are
    `SUB_FRAMES` end to end in a stretch."""
    rate, samples = read.mask.sample_rate, read.mask.samples
    size = min(round(stretch_s * rate), samples)
    length = averaging.frame_length
    if not given:
        length = min(length, max(size // SUB_FRAMES, SHORTEST_FRAME))
    if length > size:
        raise refused(f'a stretch of {lasting(stretch_s)} of {read.name} is '
                      f'{count_of(size, "sample")}, too few '
                      'for a spectrum')
    used = replace(averaging, frame_length=length, overlap=0.5, start=0.0, frames=1)
    whole = masked_psds(read.history, read.mask, used.filled(samples, rate),
                        channels=read.channels, repairs=read.repairs, bands=read.bands)
    each = replace(used, frames=used.most_frames(size, rate))
    starts = range(0, samples - size + 1, max(size // 2, 1))
    # a row for each channel, over all the captures of one a controller saved apart
    keys = list(dict.fromkeys(map(read.history.channel_key, read.channels)))
    top, least = np.full(whole.spectrum.ordinate.shape, -np.inf), [0] * len(keys)
    dof = np.full(len(keys), np.inf)
    count, most = [0] * len(keys), 0
    for done, channel in enumerate(read.channels):
        progress(done, len(read.channels))
        k = keys.index(read.history.channel_key(channel))
        # a stretch the mask took more than half of says little: too few frames, and the highest
        # of many poor estimates is the noise of the estimate
        one = highest_psd(read.history, read.mask, each, size, starts, channel,
                          least=max(each.frames // 2, 1))
        if one is not None:
            top[k] = np.maximum(top[k], one.values)
            dof[k] = min(dof[k], one.dof)
            least[k] = one.frames if not count[k] else min(least[k], one.frames)
            count[k] += one.stretches
        most = max(most, len(starts))
        if not count[k]:
            raise refused(f'the mask leaves no stretch of {lasting(stretch_s)} of '
                          f'{read.history.record_label(channel)} half whole')
    spectrum = whole.spectrum
    spectrum.ordinate[:] = top
    spectrum.statistical_dof = dof
    entries = []
    for k, quality in enumerate(whole.quality):
        held = quality.as_dict()
        said = (f'maximax: the highest of {count[k]} of {most} stretches of '
                f'{lasting(size / rate)}, '
                f'half overlapped, each an average of {count_of(least[k], "frame")} or more. The '
                f'highest of '
                'several estimates reads high, the more so the fewer frames each has')
        entries.append({**held, 'frames': int(least[k]), 'equivalent_frames': float(dof[k]) / 2.0,
                        'frames_unmasked': int(each.frames), 'stretches': count[k],
                        'stretches_unmasked': most, 'notes': [*held['notes'], said]})
    return spectrum, entries, used, f'{lasting(size / rate)} stretches'


def _keeping_marks(spectrum: Any, history: TimeHistory, channels: Sequence[int] | None,
                   how: str) -> None:
    """Begin a spectrum's comments as its record's begin, which is where a table and a model's
    prediction are marked, and say how it was made."""
    own = [str(text or '').strip() for text in kept.own_comments(history)]
    texts = ([own[k] for k in channels] if channels is not None
             and len(channels) == spectrum.num_records
             else [next((text for text in own if text), '')] * spectrum.num_records)
    spectrum.comment = [f'{text}; {how}' if text else how for text in texts]


def _density(read: _Read, kind: str, params: Mapping[str, Any],
             progress: Callable[[int, int], None]
             ) -> tuple[Any, list[dict[str, Any]], str]:
    """(the spectrum, a quality entry for each of its channels or one of the matrix, the
    settings in words)."""
    used, said = read.averaging(params['frame_s'], params['overlap'])
    if kind == 'maximax':
        spectrum, entries, used, more = _maximax(read, used, params['stretch_s'],
                                                  params['frame_s'] > 0.0, progress)
        said = more
    else:
        call = masked_cpsds if kind == 'matrix' else masked_psds
        spectrum, quality = call(read.history, read.mask, used, channels=read.channels,
                                 repairs=read.repairs, bands=read.bands, progress=progress)
        entries = [each.as_dict() for each in quality]
    most = kept.mostly_masked(read.name, read.mask, read.channels, 'The spectrum',
                              together=True)
    if most is not None:
        read.holds(most, 'look')
    lost = check_losses(entries, read.mask, read.channels, read.name)
    if lost is not None:
        if not any(each['kind'] == lost.kind for each in read.findings):
            read.holds(lost)
        for each in entries:                    # the finding says it, once
            each['notes'] = [said for said in each.get('notes') or ()
                             if not said.startswith(LOUDER_LEFT_OUT)]
    known = [] if read.screen is None else [each for _number, each in kept.in_force(read.screen)]
    for each in known if kind == 'matrix' else ():
        # the cross terms hold a skew nobody could tell, and the screen alone would keep it to itself
        if each['kind'] == 'skew_not_determined' and not each['action'] and not any(
                (held['kind'], held['channel']) == (each['kind'], each['channel'])
                for held in read.findings):
            read.holds(kept.finding_of(each))
    for each in known if kind == 'matrix' else ():
        if each['kind'] == 'drift' and each['action'] != 'drop_cross_terms':
            read.notes.append(f'The cross terms between {each["details"]["against_name"]} and '
                              f'{each["channel_name"]} are used, though the time between the two '
                              'changes along the record')
    if kind != 'maximax' and not any(each['kind'] == 'few_averages' for each in known):
        fewest = min(entries, key=lambda each: each['frames'])
        if fewest['frames'] < LEAST_FRAMES:
            rows = read.channels if kind == 'matrix' else [
                k for k in read.channels
                if read.history.channel_key(k) == list(dict.fromkeys(map(
                    read.history.channel_key, read.channels)))[entries.index(fewest)]]
            short, fill = short_gaps(read.mask, rows, used, fewest['frames'])
            finding = SpecifyFinding.of(
                'few_averages', record_name=read.name, measured=float(fewest['frames']),
                unit='frames', measure='averaged', limit=float(LEAST_FRAMES),
                facts={'equivalent_frames': fewest['equivalent_frames'], **short},
                effect=scatter_said(fewest['frames'], fewest['equivalent_frames']) + fill)
            read.holds(finding)
    words = (f'{count_of(used.frame_length, "sample")} to a frame, {used.window}, '
             f'{100.0 * used.overlap:.3g} % overlap, {said}')
    _keeping_marks(spectrum, read.history, read.channels,
                   {'density': 'power spectral density', 'matrix': 'cross-spectral matrix',
                    'maximax': 'maximax power spectral density'}[kind] + f': {words}')
    return spectrum, [read.judged(each, kind) for each in entries], words


def _band(reads: Sequence[_Read], params: Mapping[str, Any]) -> tuple[float, float]:
    """One band for every event of every record, so that their spectra share lines."""
    top = params['high_hz'] or min(read.mask.sample_rate / 10.0 for read in reads)
    low = params['low_hz'] or max(max(1.0, *(1.0 / shock.duration for shock in read.windows))
                                  for read in reads)
    if not low < top:
        raise refused(f'the spectrum would run from {hertz(low, top)}: the shortest '
                      'event holds no cycle of the highest frequency; state the band, or mark '
                      'a longer event', detail=of_param('low_hz', 'high_hz'))
    return low, top


def _response(read: _Read, params: Mapping[str, Any], band: tuple[float, float],
              progress: Callable[[int, int], None]
              ) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    """The shock response spectra of a record's events, each kind one object with a curve per
    channel and event, and a quality entry an event."""
    from hertzforge.core.data import Srs

    history = read.history
    dofs = [str(history.response_dof[k]) for k in read.channels
            if history.ordinate_dim[k] == 'acceleration']
    if not dofs:
        raise refused(f'{read.name} has no acceleration channel to read a shock from')
    other = len(read.channels) - len(dofs)
    if other:
        read.notes.append(f'{count_of(other, "channel", verb="are")} not accelerations and were '
                          f'not read')
    if read.screen is not None and not read.shock:
        raise refused(f'{read.name} was screened as {SIGNAL_LABELS[read.screen["signal"]].lower()}'
                      ' data, whose checks and repairs a shock does not take; screen its record '
                      'again as a shock')
    most = highest_high_pass(band[1])
    for each in read.repairs:
        # the ceiling was held to the highest frequency stated at Screen
        if each.kind == 'high_pass' and each.settings['corner'] > most * (1.0 + 1e-5):
            raise refused(f'{read.name} was high-passed at {hertz(each.settings["corner"])}, and a '
                          f'shock read to {hertz(band[1])} takes {hertz(most)} or lower; screen '
                          'it again with that highest frequency')
    pyro = read.screen is not None and read.screen['signal'] == 'pyroshock'
    parts: dict[str, list[Any]] = {}
    entries = []
    for number, shock in enumerate(read.windows, 1):
        progress(number - 1, len(read.windows))
        event = reduce_event(history, shock, per_octave=int(params['per_octave']),
                             q=params['q'], low=band[0], high=band[1], name=f'shock {number}',
                             dofs=dofs, valid=read.mask, pyroshock=pyro, curves=False)
        good = [k for k, dof in enumerate(event.dofs) if dof not in event.rejected]
        for kind, spectrum in event.spectra.items():
            parts.setdefault(kind, []).append((spectrum, good))
        bands: dict[str, Any] = {}
        for each in event.findings:
            if each.default_action == 'limit_band' and each.bands:
                bands.setdefault(each.channel_name, []).extend(each.bands)
        for each in event.findings:
            # the default was taken; what only a person can settle blocks an issue all the same
            read.holds(replace(each, details={**each.details, 'event': event.name}),
                       'blocks' if each.person_only else 'look')
        a, b = shock.bounds(read.mask.sample_rate)
        entries.append({
            'channels': [event.dofs[k] for k in good], 'event': event.name,
            'share_valid': float(np.mean([read.mask.valid_of(k, a, b).mean()
                                          for k in read.channels])),
            'repairs': [each.as_dict() for each in read.repairs], 'bands_not_valid': bands,
            'source': history.source,
            'notes': [f'{event.name}: {each.describe()} {ACTIONS[each.default_action]}'
                      for each in event.findings]
            + [f'{event.name}: {said}' for said in event.not_judged]})
    if not any(good for held in parts.values() for _spectrum, good in held):
        raise refused(f'no channel of {read.name} is valid in any event: '
                      + ' '.join(note for each in entries for note in each['notes']))
    out = {}
    words = (f'Q = {params["q"]:g}, 1/{int(params["per_octave"])} octave, '
             f'{hertz(band[0], band[1])}, {len(read.windows)} '
             f'event{"s" * (len(read.windows) != 1)}')
    for kind, held in parts.items():
        rows = [(spectrum, k) for spectrum, good in held for k in good]
        first = held[0][0]
        out[kind] = Srs(
            first.abscissa, np.array([spectrum.ordinate[k] for spectrum, k in rows]),
            response_dof=[spectrum.response_dof[k] for spectrum, k in rows],
            ordinate_dim=['acceleration'] * len(rows),
            ordinate_unit=[spectrum.ordinate_unit[k] for spectrum, k in rows],
            comment=[spectrum.comment[k] for spectrum, k in rows],
            block=[spectrum.block[k] for spectrum, k in rows], q=params['q'], kind=kind)
        out[kind].source = history.source
    return out, [read.judged(each, 'shock') for each in entries], words


SPECTRA = {'density': 'PSDs', 'matrix': 'CPSDs', 'maximax': 'Maximax PSDs'}
RESPONSES = {'maximax': 'SRS', 'positive': 'Positive SRS', 'negative': 'Negative SRS'}


def _wanted(read: _Read, spectrum: str) -> list[str]:
    """What to make of a record: what was asked for, or what it calls for."""
    if spectrum != 'random':
        if spectrum == 'matrix' and read.chosen('drop_cross_terms'):
            raise refused(f'the cross terms of {read.name} were dropped at Screen, for the time '
                          'between its channels')
        return [spectrum]
    if read.chosen('maximax'):
        read.notes.append('maximax: chosen at Screen for a level that is not steady')
        return ['maximax']
    count = len(read.channels)
    if read.chosen('drop_cross_terms'):
        read.notes.append('no cross terms: dropped at Screen')
    elif count > MATRIX_CHANNELS:
        read.notes.append(f'no cross terms: {count_of(count, "channel")}, over the '
                          f'{MATRIX_CHANNELS} they are '
                          'made for unasked')
    elif count > 1:
        keys = {read.history.channel_key(k) for k in read.channels}
        if len(keys) == count:
            return ['density', 'matrix']
        read.notes.append('no cross terms: a channel is recorded more than once')
    return ['density']


def _frame_of(spectrum: Any, read: _Read) -> tuple[float, int]:
    """The sample interval of a record and the points of the frame its spectrum was made with."""
    rate = float(read.mask.sample_rate)
    return 1.0 / rate, round(rate / float(spectrum.abscissa[1] - spectrum.abscissa[0]))


def _room_to_reduce(reads: Sequence[_Read], spectrum: str, params: Mapping[str, Any]) -> None:
    """Refuse, before any is read, a record whose spectra would take more memory than there is
    for one step."""
    for read in reads:
        size, channels = read.mask.samples, len(read.channels)
        doing = f'Reducing {read.name}, {_extent(read.history)},'
        if spectrum == 'shock':
            events = [min(last - first, size) for first, last in (
                each.bounds(read.mask.sample_rate) for each in read.history.shocks or ())]
            refuse_over(memory_to_reduce(size, channels, events or [size], curves=False),
                        doing, f'{LESS}, or mark the shocks: only what is marked is read')
            continue
        frame = read.averaging(params['frame_s'], params['overlap'])[0].frame_length
        cross = spectrum == 'matrix' or (spectrum == 'random' and 1 < channels <= MATRIX_CHANNELS)
        refuse_over(memory_to_average(size, channels, frame, cross), doing,
                    LESS + (', or a shorter frame' if cross else ''))


def reduce_data(project: Any, params: Resolved) -> list[dict]:
    """`project.reduce_data`: the spectra of each record named, or of each time history of the
    derivation's event, its screened copy where it has one."""
    from hertzforge.io.module_lines import run_at

    names, notes = _named(project, params, screened=True)
    spectrum = params['spectrum']
    with core_refusals():
        reads = [_Read(name, project[name]) for name in names]
    if not spectrum:
        event = _event(project, params['derivation'])
        shock = (event['kind'] == 'shock' if event is not None
                 else all(read.shock for read in reads))
        spectrum = 'shock' if shock else 'random'
    params = _settled(params, names, spectrum=spectrum)
    views, rows = [], []
    with step_of(project, REDUCE, params, 'reduce',
                 {'source': names[:1], 'more': names[1:]}) as step:
        used = []
        for read in reads:
            if not read.why and not read.channels:
                read.why = 'Every channel is left out: ' + '; '.join(
                    dict.fromkeys(read.out.values()))
            if read.why:
                notes.append(f'{read.name} was left out: {read.why}.')
                step.quality.append({**read.judged({'channels': [], 'share_used': 0.0}, ''),
                                     'notes': [f'Left out: {read.why}']})
            else:
                used.append(read)
        if not used:
            raise refused('every record is left out: ' + ' '.join(notes))
        made: list[tuple[_Read, str, Any]] = []

        def labelled(read: _Read, entry: dict[str, Any]) -> dict[str, Any]:
            return {**entry, 'source': entry.get('source') or _label_of(
                project, params['derivation'], read.name)}

        with core_refusals():
            _room_to_reduce(used, spectrum, params)
            for read in used:
                notes += _held_whole(read.history, read.name)
            bar = Passed(len(used))
            if spectrum == 'shock':
                for read in used:
                    read.windows = _windows(read)
                band = _band(used, params)
                for number, read in enumerate(used):
                    bar.at(number)
                    out, entries, words = _response(read, params, band, bar.within)
                    made += [(read, RESPONSES[kind], out[kind]) for kind in RESPONSES]
                    step.quality += entries
                    rows += [_row(read, 'SRS', labelled(read, each), words) for each in entries]
            else:
                for number, read in enumerate(used):
                    bar.at(number)
                    kinds = _wanted(read, spectrum)
                    for done, kind in enumerate(kinds):
                        bar.within(done, len(kinds))
                        out, entries, words = _density(read, kind, params, bar.within)
                        made.append((read, SPECTRA[kind], out))
                        step.quality += entries
                        rows += [_row(read, SPECTRA[kind], labelled(read, each), words)
                                 for each in entries]
        with project.journal_as(f'# Reduce Data on {names!r} is not replayable'):
            for read, called, out in made:
                step.produced.append(project._derive(read.name, out, after(read.name, called)))
                for entry in step.quality:
                    if entry['record'] == read.name:
                        entry.setdefault('made', []).append(len(step.produced) - 1)
        # by what was made: what a record calls for is known only now
        maximax = any(called == SPECTRA['maximax'] for _read, called, _out in made)
        notes += unused(next(op for op in OPERATIONS if op.id == REDUCE), params.with_values(
            {**params, 'spectrum': 'maximax' if maximax else spectrum}))
        step.note = joined(notes)
    notes += [f'{entry["record"]}: {note}' for entry in step.quality
              for note in entry.get('notes', ()) if entry.get('channels')]
    shaken = [_fact(read.name, run_at(1.0 / dt, points)[1])
              for read, called, out in made if called == SPECTRA['matrix']
              for dt, points in [_frame_of(out, read)]]
    if shaken:
        views.append(v.reading('Several-shaker modules', shaken))
    drawn = [name for name in step.produced if not name.endswith(('CPSDs', 'tive SRS'))
             and not _is_matrix(project[name])]
    views += [_plot(project, name) for name in drawn[:MOST_PLOTS]]
    if len(drawn) > MOST_PLOTS:
        notes.append(f'{len(drawn) - MOST_PLOTS} more {agreeing(len(drawn) - MOST_PLOTS, "were")} '
                     f'made and not drawn here.')
    views.append(v.table('Reduced', (
        'Record', 'Spectrum', 'Channels', 'Frames available',
        'Frames used, nothing masked in them', 'Independent frames they are worth', 'Share used [%]', 'Level of frames left out [dB]', 'Settings', 'Data'), rows))
    waits = [(unmarked(kept.named(kept.finding_of(each), read.name)),
              ACTIONS[each['default_action']])
             for read in reads for each in read.findings
             if each['severity'] == 'blocks' or each['kind'] in OF_THE_DATA]
    if waits:
        views.append(v.table('Found while reducing', ('Finding', 'Default action'), waits))
    if notes:
        views.append(v.reading('Notes', v.notes(dict.fromkeys(notes), 'warn')))
    return views


def _windows(read: _Read) -> list[Any]:
    """The events of a shock record: those marked, or the whole record as one, and said."""
    from hertzforge.core.shocks import Shock

    rate, samples = read.mask.sample_rate, read.mask.samples
    if read.history.shocks:
        return [each.clipped(samples, rate) for each in read.history.shocks]
    read.notes.append(f'{read.name} has no shock marked, so the whole {lasting(samples / rate)} '
                      f'was '
                      'read as one, with no quiet stretch ahead of it. Mark its shocks with '
                      'Propose Shocks or Mark Shock and reduce the marked record')
    return [Shock(0.0, samples / rate)]


def _is_matrix(obj: Any) -> bool:
    return bool(getattr(obj, 'reference_dof', None)) and any(
        a != b for a, b in zip(obj.reference_dof, obj.response_dof, strict=True) if a)


def _row(read: _Read, called: str, entry: Mapping[str, Any], words: str) -> list[str]:
    share, level = entry.get('share_used'), entry.get('dropped_level_db')
    return [read.name, called, ', '.join(entry['channels']),
            '' if entry.get('frames_unmasked') is None else str(entry['frames_unmasked']),
            '' if entry.get('frames') is None else str(entry['frames']),
            '' if entry.get('equivalent_frames') is None else f'{entry["equivalent_frames"]:.3g}',
            '' if share is None else f'{100.0 * share:.4g}',
            '' if level is None else f'{level:.3g}', words, label_words(entry.get('source'))]


def _plot(project: Any, name: str) -> dict[str, Any]:
    import hertzforge as hz
    from hertzforge.drawing.viz.waterfall import waterfall_arrays, waterfall_group

    from .ops_project import _curve

    data = project[name]
    records, _left = waterfall_group(data, None)
    drawn = waterfall_arrays(data, records[:MOST_CURVES], unit_system=hz.SI, exponents=False)
    on = axes(data, drawn['drawn'][0], 'magnitude', drawn)
    lines = [_curve(data.record_label(record), 'measured', data, x, y, 'magnitude')
             for record, (x, y) in zip(drawn['drawn'], drawn['curves'], strict=True)]
    more = data.num_records - len(lines)
    return v.spectrum(name + (f', {more} of its curves not drawn' if more else ''), *on, lines)


# ---- suggesting -----------------------------------------------------------------------------


def suggested_frame(project: Any, names: Sequence[str]) -> tuple[float, str, list[list[str]]]:
    """(the frame length in seconds, why, a row per record with what is proposed for it): the
    longest that leaves `LEAST_FRAMES` frames whole in every record used, one for all of them so
    that their lines match."""
    rows, lengths, reasons = [], [], []
    for name in names:
        read = _Read(name, project[name])
        why = read.why or ('' if read.channels else 'Every channel is left out')
        valid = 0.0 if read.mask is None or not read.channels \
            else read.mask.take(read.channels).share_valid()
        if not why and valid < LEAST_VALID:
            why = f'{100.0 * valid:.3g} % of it is data in every channel'
        if why:
            rows.append([name, 'Leave out', '', '', f'{why}.'])
            continue
        rate = read.mask.sample_rate
        longest = min(round(FRAME_S * rate), read.mask.samples)
        length, frames = _frames_for(read.mask, read.channels, longest)
        reason = (f'{lasting(length / rate)} gives lines {hertz(rate / length)} apart and {frames} '
                  f'whole frames half overlapped, against the {LEAST_FRAMES} wanted')
        if read.mask.samples / rate < FRAME_S or length < longest:
            reason += '; a longer frame leaves fewer'
        lengths.append(length / rate)
        reasons.append(f'{name}: {reason}')
        rows.append([name, 'Use' if frames >= LEAST_FRAMES else 'Look at it: too few frames',
                     f'{length / rate:.6g}', str(frames), ' '.join([reason + '.', *_becomes(read)])])
    if not lengths:
        raise refused('no record is left to average: ' + ' '.join(f'{r[0]}: {r[4]}' for r in rows))
    at = int(np.argmin(lengths))
    return lengths[at], reasons[at], rows


def frame_choices(project: Any, names: Sequence[str], seconds: float) -> list[dict[str, Any]]:
    """The frame lengths a person chooses among for these records: `seconds`, and the frames of a
    power of two points either side of it at each record's rate, longest first, each with its
    lines, the whole frames the record holds, and whether the several-shaker modules run its
    lines (`io.module_lines.run_at`)."""
    from hertzforge.io.module_lines import run_at

    out, seen = [], set()
    for name in names:
        read = _Read(name, project[name])
        if read.why or not read.channels or read.mask is None:
            continue
        rate, points = float(read.mask.sample_rate), round(seconds * read.mask.sample_rate)
        below = 1 << (max(points, 2).bit_length() - 1)
        for length in sorted({points, below, 2 * below}, reverse=True):
            if length > read.mask.samples or length < SHORTEST_FRAME or (rate, length) in seen:
                continue
            seen.add((rate, length))
            runs, words = run_at(rate, length)
            out.append({
                'frame_s': length / rate, 'points': length, 'rate_hz': rate,
                'df_hz': rate / length, 'runs': runs, 'words': words,
                'frames': int(read.mask.take(read.channels).frame_starts(
                    length, max(length // 2, 1)).size)})
    return out


def _becomes(read: _Read) -> list[str]:
    """What a record's findings say its event is to become."""
    if read.screen is None:
        return ['Not screened, so nothing is known of its level or its peaks.']
    kinds = {each['kind'] for _number, each in kept.in_force(read.screen)
             if (each['channel'] is None or each['channel'] in read.channels)
             # peaks that were masked are in no average
             and (each['kind'], each['action']) != ('kurtosis', 'mask')}
    said = []
    if 'unsteady' in kinds:
        said.append('Its level is not steady: split it into events, or take the maximax.')
    if 'kurtosis' in kinds:
        said.append('Its peaks are higher than a Gaussian test of its level gives: replicate '
                    'the record, or derive the test by damage.')
    return said


def suggest_reduction(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.suggest_reduction`: how to average each record and which to leave out, with
    the reason for each. Nothing is changed."""
    names, notes = _named(project, params, screened=True)
    with core_refusals():
        value, why, rows = suggested_frame(project, names)
    views = [v.reading('Suggested', [
        _fact('Frame length', f'{value:.6g} s'), _fact('Overlap', '50 %'),
        *v.notes([f'{why}. One frame length for every record keeps their lines the same.'])]),
        v.table('Records', ('Record', 'Suggested', 'Frame length [s]', 'Frames', 'Why'), rows)]
    # a record of one channel makes no matrix, and nothing for several shakers
    several = [name for name in names if len(_Read(name, project[name]).channels) > 1]
    if several:
        views.append(v.table('Frame lengths and the several-shaker modules', (
            'Frame length [s]', 'Points', 'Lines apart [Hz]', 'Whole frames', 'Modules'),
            [[f'{each["frame_s"]:.6g}', str(each['points']), f'{each["df_hz"]:.4g}',
              str(each['frames']), each['words']]
             for each in frame_choices(project, several, value)]))
    if notes:
        views.append(v.reading('Notes', v.notes(notes, 'warn')))
    return views


def frame_length(project: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.frame_length`: what the button beside Reduce Data's frame length fills in, and
    why. Where the form's 0 already stands for it, 0. What the modules for several shakers run is
    said of a cross-spectral matrix, which only they read."""
    given = {key: str(params.get(key) or '') for key in ('source', 'more', 'derivation')}
    if given['derivation'] and not isinstance(project.get(given['derivation']), DerivationRecord):
        raise refused(f'the project has no derivation {given["derivation"]!r}')
    names, _notes = _named(project, given, screened=True)
    with core_refusals():
        value, why, _rows = suggested_frame(project, names)
    with core_refusals():
        choices = frame_choices(project, names, value)
    own = [each['words'] for each in choices
           if abs(each['frame_s'] - value) <= 1e-9 * value] if params.get('spectrum') == 'matrix' \
        else []
    if params.get('frame_s') == 0 and _is_own(project, names, value, params.get('overlap')):
        return {'value': 0.0, 'reason': '. '.join([
            f'0, the record\'s own, is already the {lasting(value)} suggested', why, *own]),
            'choices': choices}
    return {'value': float(f'{value:.6g}'), 'reason': '. '.join([why, *own]), 'choices': choices}


def _is_own(project: Any, names: Sequence[str], seconds: float, overlap: Any) -> bool:
    """Whether every record is averaged in frames of `seconds`, at the form's overlap, with none
    given."""
    for name in names:
        read = _Read(name, project[name])
        if read.why or not read.channels or read.mask is None:
            continue
        own = read.averaging(0.0, 0.0)[0]
        if own.frame_length != round(seconds * read.mask.sample_rate) or abs(
                100.0 * own.overlap - float(50.0 if overlap in (None, '') else overlap)) > 1e-9:
            return False
    return True


def high_pass_corner(project: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.high_pass_corner`: the same for Apply Action's corner."""
    name = str(params.get('data') or '')
    if name not in project or not isinstance(project[name], TimeHistory):
        raise refused(f'the project has no time history {name!r}' if name else
                      'name the screened record first: the corner is read from it', detail=of_param('data'))
    held = _screen(name, project[name])
    mask = kept.mask_of(held)
    if mask is None:
        raise refused(f'{name} could not be read, so there is nothing to filter')
    value, why = suggested_corner(mask.samples, mask.sample_rate, held['signal'],
                                  held['highest'])
    # rounded down, so that a ceiling stays one
    scale = 10.0 ** (np.floor(np.log10(value)) - 5)
    if params.get('corner_hz') == 0:
        # 0 is the one suggested: filling it in would change nothing
        return {'value': 0.0, 'reason': f'0 already stands for the one suggested, {hertz(value)}: '
                                        f'{why}'}
    return {'value': float(f'{np.floor(value / scale) * scale:.6g}'), 'reason': why}


_AS_CALLED = (f'For a random event, cross terms are made for 2 to {MATRIX_CHANNELS} channels and not '
              'for more: choose the cross-spectral matrix for a record of more channels that a '
              'test of several shakers is to read.')
RECORD = Param('source', 'Record', 'enum', options_from='objects:time_history', default='')
MORE = Param('more', 'With (blank: the first alone)', 'string', default='')
SCREENED = Param('data', 'Screened record', 'enum', options_from='objects:time_history')

#: the kinds of event a shock's questions are of, and the others
_SHOCK = ('shock',)
_NOT_SHOCK = tuple(kind for kind in KINDS if kind != 'shock')


OPERATIONS = all_whole((
    Operation(
        id=SCREEN, title='Screen Data', workspace='specify',
        summary='Check measured records for lost, flat and clipped samples, offsets, spikes, '
                'level and noise. With no record named, every time history of the event is '
                'checked. Each gets a copy with its mask and findings; the record itself is '
                'not changed. Spikes are for you to judge and are never masked here. Screening '
                'again keeps what a person stated and decided; start afresh to undo it.',
        params=(RECORD, MORE,
                Param('signal', 'Read as', 'enum', default='', options=(
                    Option('', 'By the event\'s kind'),
                    *(Option(key, label) for key, label in SIGNAL_LABELS.items()))),
                Param('lowest_hz', 'Lowest frequency of interest (0: not given)', 'number', unit='Hz',
                      default=0.0, min=0.0),
                Param('highest_hz', 'Highest frequency of a shock (0: a tenth of the sample rate)', 'number', unit='Hz',
                      default=0.0, min=0.0, event_kinds=_SHOCK),
                Param('quiet_from_s', 'Quiet from (0: none named)', 'number', unit='s', default=0.0),
                Param('quiet_to_s', 'Quiet to (0: none named)', 'number', unit='s', default=0.0),
                Param('full_scale', 'Range either way (0: not given)', 'number', default=0.0, min=0.0,
                      unit='m/s²', quantity='acceleration'),
                Param('interval_s', 'Sample interval (0: as recorded)', 'number', unit='s',
                      default=0.0, min=0.0),
                Param('shared', 'Channels with one signal ("1Z+, 2Z+" to a line)', 'string',
                      default='', multiline=True, columns=(
                          Column('Channel'), Column('Channel with the same signal')),
                      reads=('two channels of the record to a line, by name or by number, with a '
                             'comma between')),
                Param('afresh', 'Start afresh: drop what was stated and decided before',
                      'boolean', default=False), INSIDE),
        outputs=('reading', 'table'), run=screen_data, edits=True,
        cheaper=(('The time grows with the length of the record. Where the event is a part of a '
                 'long one, cut the record to it with Truncation and screen what that adds.'),
                 {})),
    Operation(
        id='project.screen_findings', title='Show Findings', workspace='specify',
        summary='What a screened record holds: each finding with its size, its default action, '
                'what else may be done and what was chosen.',
        params=(SCREENED,), outputs=('reading', 'table'), run=show_findings),
    Operation(
        id=APPLY, title='Apply Action', workspace='specify',
        summary='Do one thing about the findings numbered in a screened record: mask, repair, '
                'high-pass, leave as it is, or leave the channel or the record out. A repair '
                'clears no mark it did not repair. A pyroshock takes only a high-pass, and no '
                'shock takes one over its ceiling.',
        params=(SCREENED, Param('findings', 'Findings, by their numbers', 'string'),
                Param('action', 'Action', 'enum', options=tuple(
                    Option(key, label) for key, label in ACTION_LABELS.items())),
                Param('corner_hz', 'High-pass corner (0: the one suggested)', 'number',
                      unit='Hz', default=0.0, min=0.0, suggest='project.high_pass_corner',
                      shown_with=('action', 'high_pass')),
                Param('order', 'Order of the trend', 'integer', default=TREND_ORDER, min=1,
                      max=TREND_ORDER, step=1, shown_with=('action', 'detrend')),
                Param('longest', 'Longest gap to fill, in samples (a longer one stays '
                      'masked: a line across it would be invented data)', 'integer',
                      default=FILL_SAMPLES, min=1, max=FILL_SAMPLES, step=1,
                      shown_with=('action', 'interpolate')),
                Param('widen', 'Widen each spike by, in samples', 'integer', default=0, min=0,
                      max=32, step=1, shown_with=('action', 'interpolate')),
                Param('by', 'Your name', 'string', default=''),
                Param('why', 'Why', 'string', default='', also='text'), INSIDE),
        outputs=('reading', 'table'), run=apply_action, edits=True, previews=True),
    Operation(
        id='project.suggest_reduction', title='Suggest Settings', workspace='specify',
        summary='How to average each record and which to leave out, with the reason for each. '
                'Nothing is changed.',
        params=(RECORD, MORE, INSIDE), outputs=('reading', 'table'), run=suggest_reduction),
    Operation(
        id=REDUCE, title='Reduce Data', workspace='specify',
        summary='The spectra the later stages read, over what the mask leaves of each record: '
                'power spectral densities with the matrix of their cross terms, the maximax of a '
                'changing level, or the shock response spectra of each event. With no record '
                'named, every time history of the event is reduced. How much of each was used '
                'is recorded with the step.',
        params=(RECORD, MORE,
                Param('spectrum', 'Spectrum', 'enum', default='', options=(
                    Option('', 'By the event\'s kind', _AS_CALLED),
                    Option('random', 'Densities, as the record calls for', _AS_CALLED),
                    Option('density', 'Power spectral densities',
                           'No cross terms, whatever the number of channels.'),
                    Option('matrix', 'Cross-spectral matrix',
                           'With the cross terms, which a test of several shakers needs, for any '
                           'number of channels.'),
                    Option('maximax', 'Maximax densities'),
                    Option('shock', 'Shock response spectra'))),
                Param('frame_s', 'Frame length (0: the record\'s own)', 'number', unit='s',
                      default=0.0, min=0.0, suggest='project.frame_length',
                      event_kinds=_NOT_SHOCK),
                Param('overlap', 'Overlap, with a frame length given', 'number', unit='%',
                      default=50.0, min=0.0, max=90.0, step=5.0,
                      event_kinds=_NOT_SHOCK),
                Param('stretch_s', 'Stretch of a maximax', 'number', unit='s', default=1.0,
                      min=0.001, step=0.5,
                      event_kinds=_NOT_SHOCK),
                Param('per_octave', 'Shock lines per octave', 'enum', default='12',
                      options=(Option('6', '6'), Option('12', '12')),
                      event_kinds=_SHOCK),
                Param('q', 'Shock Q', 'number', default=DEFAULT_Q, min=Q_RANGE[0], max=Q_RANGE[1],
                      event_kinds=_SHOCK),
                Param('low_hz', 'Shock from (0: the longest cycle held)', 'number', unit='Hz',
                      default=0.0, min=0.0,
                      event_kinds=_SHOCK),
                Param('high_hz', 'Shock to (0: a tenth of the rate)', 'number', unit='Hz',
                      default=0.0, min=0.0, event_kinds=_SHOCK), INSIDE),
        outputs=('spectrum', 'table', 'reading'), run=reduce_data,
        cheaper=(('Power spectral densities alone take the least time. The cross-spectral matrix '
                 'grows with the square of the number of channels, and only a specification for '
                 'several shakers reads it.'), {'spectrum': 'density'})),
))
